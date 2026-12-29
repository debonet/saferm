"""Inspect regular files and render image comparisons for the terminal picker."""

import codecs
import ctypes
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


IMAGE_BYTES_LIMIT = 64 * 1024 * 1024
IMAGE_PIXEL_LIMIT = 100_000_000
THUMBNAIL_LIMIT = 512


def open_regular(path):
    original = os.lstat(path)
    if not stat.S_ISREG(original.st_mode):
        raise ValueError("Only regular files can be opened.")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    stream = os.fdopen(os.open(path, flags), "rb")
    if not os.path.samestat(original, os.fstat(stream.fileno())):
        stream.close()
        raise OSError("File changed while it was being opened.")
    return stream


def binary_sample(sample, *, final=False):
    try:
        text = codecs.getincrementaldecoder("utf-8-sig")().decode(sample, final=final)
    except UnicodeDecodeError:
        return True
    return any((ord(char) < 32 and char not in "\n\r\t\f") or "\x7f" <= char <= "\x9f" for char in text)


@dataclass(frozen=True)
class Raster:
    original_width: int
    original_height: int
    width: int
    height: int
    rgba: bytes

    def rgb_canvas(self, width, height, factor):
        scaled_width = max(1, min(width, round(self.original_width * factor)))
        scaled_height = max(1, min(height, round(self.original_height * factor)))
        columns = [min(self.width - 1, int((x + 0.5) * self.width / scaled_width)) * 4
                   for x in range(scaled_width)]
        result = bytearray(width * height * 3)
        for y in range(scaled_height):
            source_row = min(self.height - 1, int((y + 0.5) * self.height / scaled_height))
            start = source_row * self.width * 4
            row = b"".join(self.rgba[start + x : start + x + 3] for x in columns)
            offset = y * width * 3
            result[offset : offset + len(row)] = row
        return result


@dataclass(frozen=True)
class FileMedia:
    size: int
    binary: bool
    image: Raster | None


def inspect_media(path):
    with open_regular(path) as stream:
        size = os.fstat(stream.fileno()).st_size
        sample = stream.read(8192)
        binary = binary_sample(sample, final=len(sample) == size)
        image = None
        if sys.platform == "darwin" and (binary or b"<svg" in sample[:1024]) and size <= IMAGE_BYTES_LIMIT:
            stream.seek(0)
            data = stream.read(IMAGE_BYTES_LIMIT + 1)
            if len(data) <= IMAGE_BYTES_LIMIT:
                image = image_decoder().decode(data)
        return FileMedia(size, binary or image is not None, image)


@lru_cache(maxsize=1)
def image_decoder():
    return ImageIO()


class ImageIO:
    """Read a bounded, orientation-correct RGB thumbnail using macOS ImageIO."""

    def __init__(self):
        def framework(name):
            return ctypes.CDLL(f"/System/Library/Frameworks/{name}.framework/{name}")

        def bind(library, name, result, *args):
            function = getattr(library, name)
            function.restype = result
            function.argtypes = args
            return function

        cf, io, cg = (framework(name) for name in ("CoreFoundation", "ImageIO", "CoreGraphics"))
        pointer, size = ctypes.c_void_p, ctypes.c_size_t
        self.release = bind(cf, "CFRelease", None, pointer)
        self.data = bind(cf, "CFDataCreate", pointer, pointer, ctypes.c_char_p, ctypes.c_long)
        self.number = bind(cf, "CFNumberCreate", pointer, pointer, ctypes.c_int, pointer)
        self.number_value = bind(cf, "CFNumberGetValue", ctypes.c_bool, pointer, ctypes.c_int, pointer)
        self.dictionary = bind(cf, "CFDictionaryCreateMutable", pointer, pointer, ctypes.c_long, pointer, pointer)
        self.set_value = bind(cf, "CFDictionarySetValue", None, pointer, pointer, pointer)
        self.value = bind(cf, "CFDictionaryGetValue", pointer, pointer, pointer)
        self.source = bind(io, "CGImageSourceCreateWithData", pointer, pointer, pointer)
        self.properties = bind(io, "CGImageSourceCopyPropertiesAtIndex", pointer, pointer, size, pointer)
        self.thumbnail = bind(io, "CGImageSourceCreateThumbnailAtIndex", pointer, pointer, size, pointer)
        self.image_width = bind(cg, "CGImageGetWidth", size, pointer)
        self.image_height = bind(cg, "CGImageGetHeight", size, pointer)
        self.rgb = bind(cg, "CGColorSpaceCreateDeviceRGB", pointer)
        self.context = bind(cg, "CGBitmapContextCreate", pointer, pointer, size, size, size, size, pointer, ctypes.c_uint32)
        self.draw = bind(cg, "CGContextDrawImage", None, pointer, Rectangle, pointer)
        self.dictionary_keys = ctypes.addressof(ctypes.c_byte.in_dll(cf, "kCFTypeDictionaryKeyCallBacks"))
        self.dictionary_values = ctypes.addressof(ctypes.c_byte.in_dll(cf, "kCFTypeDictionaryValueCallBacks"))
        self.true = pointer.in_dll(cf, "kCFBooleanTrue")
        self.width_key = pointer.in_dll(io, "kCGImagePropertyPixelWidth")
        self.height_key = pointer.in_dll(io, "kCGImagePropertyPixelHeight")
        self.orientation_key = pointer.in_dll(io, "kCGImagePropertyOrientation")
        self.always_key = pointer.in_dll(io, "kCGImageSourceCreateThumbnailFromImageAlways")
        self.transform_key = pointer.in_dll(io, "kCGImageSourceCreateThumbnailWithTransform")
        self.limit_key = pointer.in_dll(io, "kCGImageSourceThumbnailMaxPixelSize")

    def property_number(self, properties, key):
        value = self.value(properties, key)
        result = ctypes.c_int64()
        if value:
            self.number_value(value, 4, ctypes.byref(result))  # kCFNumberSInt64Type
        return result.value

    def decode(self, data):
        resources = []

        def retain(pointer):
            if pointer:
                resources.append(pointer)
            return pointer

        try:
            buffer = retain(self.data(None, data, len(data)))
            source = retain(self.source(buffer, None)) if buffer else None
            properties = retain(self.properties(source, 0, None)) if source else None
            if not properties:
                return None
            width = self.property_number(properties, self.width_key)
            height = self.property_number(properties, self.height_key)
            if width <= 0 or height <= 0 or width * height > IMAGE_PIXEL_LIMIT:
                return None
            if self.property_number(properties, self.orientation_key) in (5, 6, 7, 8):
                width, height = height, width

            maximum = ctypes.c_int64(THUMBNAIL_LIMIT)
            limit = retain(self.number(None, 4, ctypes.byref(maximum)))
            options = retain(self.dictionary(None, 0, self.dictionary_keys, self.dictionary_values))
            if not limit or not options:
                return None
            self.set_value(options, self.limit_key, limit)
            self.set_value(options, self.always_key, self.true)
            self.set_value(options, self.transform_key, self.true)
            thumbnail = retain(self.thumbnail(source, 0, options))
            if not thumbnail:
                return None
            thumb_width, thumb_height = self.image_width(thumbnail), self.image_height(thumbnail)
            if not (0 < thumb_width <= THUMBNAIL_LIMIT and 0 < thumb_height <= THUMBNAIL_LIMIT):
                return None

            pixels = ctypes.create_string_buffer(thumb_width * thumb_height * 4)
            colorspace = retain(self.rgb())
            if not colorspace:
                return None
            # kCGBitmapByteOrder32Big | kCGImageAlphaPremultipliedLast.
            context = retain(self.context(pixels, thumb_width, thumb_height, 8, thumb_width * 4, colorspace, 0x4001))
            if not context:
                return None
            self.draw(context, Rectangle(0, 0, thumb_width, thumb_height), thumbnail)
            return Raster(width, height, thumb_width, thumb_height, bytes(pixels))
        finally:
            for resource in reversed(resources):
                self.release(resource)


class Rectangle(ctypes.Structure):
    _fields_ = [(name, ctypes.c_double) for name in ("x", "y", "width", "height")]


def launch_associated(path):
    absolute = os.path.abspath(path)
    if sys.platform == "win32":
        os.startfile(absolute)
    elif sys.platform == "darwin":
        result = subprocess.run(
            ["/usr/bin/open", absolute], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, text=True,
        )
        if result.returncode:
            raise OSError(result.stderr.strip() or "The associated application could not open the file.")
    else:
        subprocess.Popen(
            ["xdg-open", absolute], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True,
        )


@dataclass(frozen=True)
class ImageComparison:
    focused: Raster
    marked: Raster | None = None

    # @implements s-pi7pig
    # @implements s-pi7pik
    # @tested-by #ut-piidim
    def pixels(self, max_width, max_height, scale, absolute):
        original_width = self.focused.original_width
        original_height = self.focused.original_height
        if self.marked is not None:
            original_width = max(original_width, self.marked.original_width)
            original_height = max(original_height, self.marked.original_height)
        factor = min(max_width / original_width, max_height / original_height)
        width = max(1, min(max_width, round(original_width * factor)))
        height = max(1, min(max_height, round(original_height * factor)))
        focused = self.focused.rgb_canvas(width, height, factor)
        if self.marked is None:
            return width, height, focused
        marked = self.marked.rgb_canvas(width, height, factor)
        if absolute:
            levels = [min(255, round(2 * scale * value)) for value in range(256)]
            rgb = bytes(levels[abs(first - second)] for first, second in zip(focused, marked))
        else:
            levels = [max(0, min(255, round(value * scale + 127))) for value in range(-255, 256)]
            rgb = bytes(levels[first - second + 255] for first, second in zip(focused, marked))
        return width, height, rgb


# @implements s-pi4opn
# @tested-by #ut-pic0py
def read_only_copy(path, name):
    # The application can load the copy after the picker exits.
    name = Path(name).name
    if name in ("", ".", ".."):
        raise ValueError("The file has no valid name for the viewer.")
    directory = Path(tempfile.mkdtemp(prefix="saferm-view-"))
    target = directory / name
    try:
        with open_regular(path) as source, target.open("xb") as destination:
            shutil.copyfileobj(source, destination)
            destination.flush()
        target.chmod(stat.S_IRUSR)
    except BaseException:
        target.unlink(missing_ok=True)
        directory.rmdir()
        raise
    return target

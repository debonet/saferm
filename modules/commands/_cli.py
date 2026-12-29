"""Short command-line help and names for the command entry points."""

import argparse
import os
import sys


def command_name():
    return os.path.basename(sys.argv[0])


def short_help(usage, manual):
    return f"{usage.rstrip()}\nSee man {manual} for details.\n"


# @implements s-m8gx3r
# @implements s-u4cp6n
# @implements s-g9vn2x
# @tested-by #ut-z1gc7p
# #im-f11773ce
class UsageParser(argparse.ArgumentParser):
    def __init__(self, manual, *, usage):
        super().__init__(prog=command_name(), usage=usage)
        self.manual = manual

    def format_help(self):
        return short_help(self.format_usage(), self.manual)

    def parse_args(self, args=None, namespace=None):
        if args is None:
            args = sys.argv[1:]
        if not args:
            self.print_help()
            self.exit()
        return super().parse_args(args, namespace)


# @implements s-3wyk7p
# @tested-by #ut-rn6m2e
# @tested-by #it-61c7kq
# #im-ab5bcf67
def run_command(main):
    sys.exit(main())

# Build and verification

Statement ids: complete

## Development targets

```sh
make validate
make spec-coverage
```

* {#s-fk2pn6 <m-369pht,m-6hds2r} A fresh runtime measurement requested with `make spec-coverage` runs destructive integration tests only in a disposable macOS guest whose filesystem containment checks have passed.

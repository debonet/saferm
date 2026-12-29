# Concord gate and test containment

* {#m-369pht} The full gate reported seven missing implementation links, 36 tests without Concord IDs, and missing runtime coverage configuration.
* {#m-6hds2r} We should really do all this work within a really safe sandbox that will prohibit accidentally deleting anything important. How can you make sure that your testing can't escape your test directory?

* {#m-k9w3v2} So fix this:
  The full gate still refuses 403 regions because the tests that exercise them prove no linked specification. The coverage report lists each region and its tests.

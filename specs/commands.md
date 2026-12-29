# Commands

Statement ids: complete

## Purpose

Commands expose reversible removal and recovery through a command-line interface and optional shell aliases.

## Checkout entry points

* {#s-3wyk7p <m-7s4mdl} From the checkout root, users can execute `./saferemove`, `./saferecover`, `./safesnapshot`, `./safexpunge`, `./saferm`, `./safeexpunge`, `./migrate-legacy-dumpster`, and `./install-shell`.

## Installed shell aliases

* {#s-v2d8qx <m-7s4mdl} With the installed aliases loaded, `rm` dispatches to `saferemove`.
* {#s-g5n0mb <m-7s4mdl} With the installed aliases loaded, `unrm` dispatches to `saferecover`.
* {#s-q8kr6h <m-7s4mdl} With the installed aliases loaded, `undel` dispatches to `saferecover`.
* {#s-0he9xf <m-7s4mdl} With the installed aliases loaded, `ss` dispatches to `safesnapshot`.
* {#s-z4ac1j <m-7s4mdl} With the installed aliases loaded, `expunge` dispatches to `safexpunge`.
* {#s-2m8vqp <m-7s4mdl} With the installed aliases loaded, `delete` dispatches to `/bin/rm`.

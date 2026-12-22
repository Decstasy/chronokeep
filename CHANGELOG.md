# Changelog

All notable changes to Chronokeep are documented here. From 0.1.0 onward this
file is maintained automatically by
[release-please](https://github.com/googleapis/release-please) from
[Conventional Commit](https://www.conventionalcommits.org/) messages.

## [0.3.0](https://github.com/Decstasy/chronokeep/compare/chronokeep-v0.2.1...chronokeep-v0.3.0) (2026-12-22)


### Features

* support Python 3.13–3.15 and ship the image on 3.14 ([1f4c583](https://github.com/Decstasy/chronokeep/commit/1f4c58342d8e26d650d151f4047141433e5f57ac))


### Bug Fixes

* let a host pin a setting equal to the global default over a non-default parent ([2de2df4](https://github.com/Decstasy/chronokeep/commit/2de2df4763d4e553538139c7ecadda95f97e5a08))


### Documentation

* document pulling the published image instead of building ([078cc3e](https://github.com/Decstasy/chronokeep/commit/078cc3ed9d7d922b9515e0770e247c430a232ca0))
* mark LDAP/Vault as experimental, drop from user-facing README ([#10](https://github.com/Decstasy/chronokeep/issues/10)) ([a9b45ac](https://github.com/Decstasy/chronokeep/commit/a9b45ac4865a575cbd711050f3fe1f5089330bc6))

## [0.2.1](https://github.com/Decstasy/chronokeep/compare/chronokeep-v0.2.0...chronokeep-v0.2.1) (2026-12-21)


### Bug Fixes

* accept directory logins and IPv6 hosts, re-anchor snapshots on storage ([c0a5935](https://github.com/Decstasy/chronokeep/commit/c0a5935534a55b6240288abd0b6bfe4b8434565d))

## [0.2.0](https://github.com/Decstasy/chronokeep/compare/chronokeep-v0.1.0...chronokeep-v0.2.0) (2026-12-21)


### Features

* Alembic schema migrations + reversible key regeneration ([1bb9236](https://github.com/Decstasy/chronokeep/commit/1bb92363d603679107ec3dfe5dbb3e37c041a688))
* capture and display full rsync --stats per run ([0d5047c](https://github.com/Decstasy/chronokeep/commit/0d5047ccc952153d1c94b97745de1116b6d03ecf))
* **cli:** add reset-password for admin account recovery ([d328541](https://github.com/Decstasy/chronokeep/commit/d328541fe029c9cfcd278a6f94f49d178ecd090c))
* **db:** per-org host names (migration 0007) ([ae399cd](https://github.com/Decstasy/chronokeep/commit/ae399cde0ebf6ea9536da770514af4c821784249))
* **deploy:** public HTTPS stack (Traefik + Let's Encrypt/lego) + host firewall ([31391e0](https://github.com/Decstasy/chronokeep/commit/31391e007aa7fa8d479cb036f064423640d211b9))
* fleet storage totals, search/filter/sort, safer restore, mirror tooltips ([7dbe58d](https://github.com/Decstasy/chronokeep/commit/7dbe58d149c63d81a4478fa32777b09d134e5608))
* **fleet:** filter the overview by organization and group ([aec0091](https://github.com/Decstasy/chronokeep/commit/aec00910c0bfcf85e9869907da24e1195fad3880))
* **groups:** nested groups — parent_id + chain-aware resolver ([0f5520a](https://github.com/Decstasy/chronokeep/commit/0f5520a782ecdcf25efc747080a76fe60f97d2f0))
* initial Chronokeep release ([fb0c379](https://github.com/Decstasy/chronokeep/commit/fb0c379b750d32fdc79d85af674b21630152f401))
* **orgs:** organization, nested-group & user management UI + RBAC hardening ([93e5806](https://github.com/Decstasy/chronokeep/commit/93e5806eec8717e60fdba48d2698c324fe980343))
* **orgs:** schedule builder on org/group forms; manage group hosts; readability fixes ([3475223](https://github.com/Decstasy/chronokeep/commit/347522300f689b833879280f0c05c1489f6429a2))
* per-host SSH keys, encrypted secrets at rest, working password auth ([8c2cc25](https://github.com/Decstasy/chronokeep/commit/8c2cc2578b7fc1577ec39b4d7318a9c66c5706d7))
* **rbac/hierarchy:** org&gt;group&gt;host tree + inheritable settings foundation ([425416c](https://github.com/Decstasy/chronokeep/commit/425416c4451c3d6e10012c6f6583b7fc597ab1dd))
* **rbac:** enforce org-scoped roles across every route ([481059b](https://github.com/Decstasy/chronokeep/commit/481059bb07d9b1394319f077896050b83f910101))
* run abort, delete-with-data, log retention, global/per-source SSH options, settings page ([ec7edac](https://github.com/Decstasy/chronokeep/commit/ec7edac6911ba3df755bad0eb137cf71df7a1b23))
* **runner:** stream rsync progress for live run feedback ([28826e8](https://github.com/Decstasy/chronokeep/commit/28826e84114bc038c60af48dc40b60dbce4617e3))
* **schedule:** friendly schedule builder with live next-run preview ([7607102](https://github.com/Decstasy/chronokeep/commit/7607102066c92ed574ecdaa33b9f0fb75291b117))
* **schedule:** local-time schedules, honest fleet health, reject bad crons ([18e045e](https://github.com/Decstasy/chronokeep/commit/18e045e19016f9518968ff950b310597b6b0d52d))
* **ui:** dark/light theme toggle in the top bar (dark stays default) ([9cfaba8](https://github.com/Decstasy/chronokeep/commit/9cfaba86a1bef1a627798875d444175c1070fc22))
* **ui:** live run progress + sensible auto-refresh ([49a5c9c](https://github.com/Decstasy/chronokeep/commit/49a5c9c3b96b0d704fee032f7aca9bbcba434269))


### Bug Fixes

* **compose:** stop shipping a public signing key; load config from .env ([35b2cab](https://github.com/Decstasy/chronokeep/commit/35b2cab7934c18ff0e478ded5ed67cc888a8061d))
* dev --reload watched backup storage and restarted backups mid-run ([d26898d](https://github.com/Decstasy/chronokeep/commit/d26898d311dff37e4f373052ff8d384123dcd6d8))
* **fleet:** search now hides filtered rows; sort toggles asc/desc ([cbd9925](https://github.com/Decstasy/chronokeep/commit/cbd992519495352619240ac59e505dd1cf4d477b))
* **migrations:** don't cascade-delete backup_runs during a batch rebuild ([a572cb4](https://github.com/Decstasy/chronokeep/commit/a572cb4c5ca86a0a40a54566335300c4e2ee5a6a))
* parse rsync --stats under any locale (German thousands separator) ([2af3712](https://github.com/Decstasy/chronokeep/commit/2af371230df3652fb8579282fd064cb58e05aaeb))
* recycle dead snapshot dirs; keep logs for live snapshots; abort races ([25df925](https://github.com/Decstasy/chronokeep/commit/25df92545d36c5ebe6d11f30d3fafd4daae733d5))
* resolve /sources/new by constraining id routes to integers ([c171f73](https://github.com/Decstasy/chronokeep/commit/c171f738af5cbf0858ba7b338f4e3e47e6e35dd5))
* responsive retention ribbon that fits any slot count ([2f93128](https://github.com/Decstasy/chronokeep/commit/2f93128687cbbf1f337a0e7042487a9ba620d0fc))
* restore dot glow, close Run-now feedback gap, label finishing phase ([1dcab79](https://github.com/Decstasy/chronokeep/commit/1dcab79a4d89c0eaef4727ab5cf376fd0646ecbc))
* **restore:** don't follow symlinks when browsing a snapshot ([50aa073](https://github.com/Decstasy/chronokeep/commit/50aa073e0659e2e381fb4c928b2323cfb5f62533))
* retention ribbon cells collapsed to 0 width (invisible graph) ([338f82f](https://github.com/Decstasy/chronokeep/commit/338f82f620a4239c3e925448812fa06fc31ca2c8))
* ribbon empty cells inflated by generic .empty padding ([33174b1](https://github.com/Decstasy/chronokeep/commit/33174b1cff6e3e007eb687e479cb473baea5bd63))
* **schedule:** force 24h time, drop locale-dependent AM/PM picker ([2f0071e](https://github.com/Decstasy/chronokeep/commit/2f0071e2304429ec1dc699b4151d9262d7e5abdd))
* **settings:** blank form fields inherit instead of pinning an override ([8bb2912](https://github.com/Decstasy/chronokeep/commit/8bb2912a78158c5c627fb1283ef7848798fb2835))
* validate remote SSH identity and sandbox snapshot names in restore ([87c6914](https://github.com/Decstasy/chronokeep/commit/87c6914955c30f34bfcd2cbe04441014bb4ed1f4))


### Documentation

* **cli:** add `make reset-password` target pointing at the live data dir ([4d9fc8b](https://github.com/Decstasy/chronokeep/commit/4d9fc8b4ba830fade8dd8f6e992d6ca3c00dfbc0))
* cover the schedule builder and fleet org/group filters; refresh dashboard shot ([35b27f2](https://github.com/Decstasy/chronokeep/commit/35b27f25aa88cd0906e0e85fc2fdd6f547d6b2aa))
* note local-time schedules + TZ; refresh dashboard screenshot ([5ca0710](https://github.com/Decstasy/chronokeep/commit/5ca07102fa534d7c491132473b242d96b088b2fb))
* point README + SECURITY at the public deployment stack ([fe60d9b](https://github.com/Decstasy/chronokeep/commit/fe60d9b2912fb66f6f868f97efe2d718b1810580))
* refresh dashboard + source screenshots with current UI ([2d16231](https://github.com/Decstasy/chronokeep/commit/2d162312444778a503377307c34726d83c45af05))
* refresh README + CONTRIBUTING for recent features and workflow ([42af9d9](https://github.com/Decstasy/chronokeep/commit/42af9d96c5554de22ea7e10875ee066520462277))

## 0.1.0 (2026-12-13)

Initial release — hard-link incremental SSH/rsync backups with a web admin,
per-source scheduling and retention, guided restore, local/LDAP/Vault auth, and
a single-container Docker image.

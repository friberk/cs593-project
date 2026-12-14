# The TLA+ tools MAGE runs

`tla2tools.jar` is the TLA+ tools of the tlaplus project (SANY and TLC), kept here by MAGE
(ADR 0057). MAGE runs it only as `tla2sany.SANY`, `tla2sany.xml.XMLExporter` and `tlc2.TLC`.

- **From:** `https://github.com/tlaplus/tlaplus/releases/download/v1.8.0/tla2tools.jar`, fetched
  on 2026-12-05.
- **Version:** TLC prints `TLC2 Version 2026.12.03.193208 (rev: 5073dc5)`; the manifest says
  `Implementation-Version: 2.0 2026-12-03` and `X-Git-Revision:
  5073dc59fc5b1e90558b178f034f910a0d1aab2d` (the CalVer tag `2026.12.03.193208` of
  tlaplus/tlaplus).
- **SHA-256:** `05d7411488abe0abaa2a9f6c8cbb2a1cfa5003e25775b3b8e4c80999bb32f63e`
  (`mage_infra.specs.located.JAR_SHA256`; a unit test holds the file to it).
- **Why a copy:** `v1.8.0` is a pre-release, and upstream's build replaces the file behind that
  address at every commit to its master branch, so no download of it can be pinned by its hash.
- **Licence:** MIT, `LICENSE` beside it (tlaplus/tlaplus's, at that commit). The jar also holds
  its bundled libraries' own licences (`CommonsMath-LICENSE.txt`, `jline-LICENSE.txt`,
  `META-INF/LICENSE.md`).

To move to another build: replace the jar, its version and hash in `located.py` and here, and run
every test that runs the real SANY or TLC (ADR 0057 says what to measure again).

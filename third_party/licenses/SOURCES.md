# Upstream licence sources for the C-Series NOTICE

Fetched 2026-10-15 (sections 5 and 9: 2026-10-19). Every text in this directory was downloaded verbatim from the URL listed next to it; none was written by hand. "Status" means:

- **verified**: the text comes from the exact version or commit that ships, and the version was confirmed against the shipped artifact (hash, `go version -m`, a pinned build file, or the image).
- **closest-tag**: the text is from the nearest upstream tag because the shipped copy has no version.
- **unverified**: no upstream text could be obtained.

Where the repo artifact was compared against upstream, the check is listed under "Evidence".

---

## 1. Oniguruma (inside the shiki WebAssembly bundle)

**Evidence.** I base64-decoded the wasm in `system-apps/circles/assets/wasm-BnjxR4X6.js` (the workbench copy is byte-identical according to inventory.csv). Its sha256 is `fd885c2d12e5951e59d761ebd4a006e06254b1491fd6f530c92b69fb4d8d77d9`, which matches `release/onig.wasm` in the npm package `vscode-oniguruma@1.7.0` byte for byte. `@shikijs/engine-oniguruma@4.2.0` (circles-web/package-lock.json) declares `"devDependencies": {"vscode-oniguruma": "1.7.0"}` in its package.json and inlines that wasm. In the git tree at vscode-oniguruma tag `v1.7.0` (commit 716aeaa2), the submodule `deps/oniguruma` points to kkos/oniguruma commit `08d36110c5670c815ad6d6f969e578049d209080`. The GitHub compare API reports that commit as identical to tag `v6.9.8`, and `src/oniguruma.h:37-39` at that commit defines 6.9.8.

**Surprise.** vscode-oniguruma's own NOTICES.txt says "oniguruma version 6.9.5_rev1". That is stale: the pinned submodule is 6.9.8. The wasm also contains Microsoft's MIT-licensed glue code (`onig.cc`: `createOnigScanner`, `findNextOnigScannerMatch`), so vscode-oniguruma is a second component inside the binary, separate from shiki's own MIT licence.

| file | component | version | SPDX | URL fetched | status |
|---|---|---|---|---|---|
| oniguruma-6.9.8.LICENSE | Oniguruma (K.Kosako) | 6.9.8 (commit 08d36110) | BSD-2-Clause | https://raw.githubusercontent.com/kkos/oniguruma/v6.9.8/COPYING | verified |
| vscode-oniguruma-1.7.0.LICENSE | vscode-oniguruma (Microsoft) | 1.7.0 | MIT | https://raw.githubusercontent.com/microsoft/vscode-oniguruma/v1.7.0/LICENSE.txt (byte-identical to the npm tarball's LICENSE.txt) | verified |
| vscode-oniguruma-1.7.0.NOTICE | vscode-oniguruma third-party notices | 1.7.0 | (notice) | https://raw.githubusercontent.com/microsoft/vscode-oniguruma/v1.7.0/NOTICES.txt (byte-identical to npm) | verified |

**Duty.** BSD-2-Clause §2 requires a binary redistribution to reproduce the Oniguruma copyright notice, conditions and disclaimer in its documentation. MIT requires vscode-oniguruma's copyright and permission notice to be included.

## 2. Lucide / Feather (paths copied into dashboard/base/js/icons.js)

| file | component | version | SPDX | URL fetched | status |
|---|---|---|---|---|---|
| lucide-0.500.0.LICENSE | Lucide | 0.500.0 (lucide-react version in circles-web/package-lock.json) | ISC | https://raw.githubusercontent.com/lucide-icons/lucide/0.500.0/LICENSE (byte-identical to `package/LICENSE` in https://registry.npmjs.org/lucide-react/-/lucide-react-0.500.0.tgz) | verified |
| feather-4.29.2.LICENSE | Feather (Cole Bemis) | v4.29.2 (latest tag) | MIT | https://raw.githubusercontent.com/feathericons/feather/v4.29.2/LICENSE | closest-tag |

**Note.** Lucide's LICENSE carries only the ISC text plus the line "portions … held by Cole Bemis 2013-2022 as part of Feather (MIT)". It does not include the MIT text. I cannot tell which Feather release Lucide forked from, so I used the latest tag. The v4.28.0 LICENSE is the same apart from its copyright line ("2013-2017" instead of "2013-2023").

**Duty.** ISC: keep Lucide's copyright and permission notice. MIT: keep Feather's copyright and permission notice.

## 3. shadcn/ui and AI Elements (copied component source)

**shadcn/ui origin.** All four `components.json` files use `$schema: https://ui.shadcn.com/schema.json` with `style: new-york`. I normalised whitespace and semicolons and dropped import lines, then compared `app-web-kit/ui/*.tsx` against `apps/v4/registry/new-york-v4/ui/*.tsx` at tag `shadcn@4.21.5`. Twelve of 15 files match exactly; dialog differs by 5 lines, textarea by 2 and command by 2. The workbench-web/circles-web `ui/*` files are re-export shims (`export * from "@kit/ui/input"`). shadcn components carry no per-component version, so I used the latest CLI tag.

**AI Elements origin.** The upstream is **vercel/ai-elements** (https://github.com/vercel/ai-elements, source in `packages/elements/src/`). I rewrote upstream's `@repo/shadcn-ui/` imports to `@/` and diffed every file at tag `ai-elements@1.9.1`. These match exactly: chain-of-thought, shimmer, sources, task and prompt-input. These have small local edits: conversation (2 lines) and reasoning (2). These are substantially modified: code-block (34), message (37/42) and tool (151/144). Tags 1.9.0, 1.9.1 and main give identical results, and every older tag diverges more.

| file | component | version | SPDX | URL fetched | status |
|---|---|---|---|---|---|
| shadcn-ui-4.21.5.LICENSE | shadcn/ui | registry at tag shadcn@4.21.5 | MIT | https://raw.githubusercontent.com/shadcn-ui/ui/shadcn@4.21.5/LICENSE.md | closest-tag (components are unversioned) |
| ai-elements-1.9.1.LICENSE | AI Elements (Vercel) | 1.9.x (1.9.0 and 1.9.1 are indistinguishable for these files) | Apache-2.0 | https://raw.githubusercontent.com/vercel/ai-elements/ai-elements@1.9.1/LICENSE | verified (origin and version by content match) |
| Apache-2.0.txt | full Apache License 2.0 text | — | Apache-2.0 | https://www.apache.org/licenses/LICENSE-2.0.txt | verified |

**Surprises.** (a) The repo's LICENSE is only the short Apache boilerplate ("Copyright 2023 Vercel, Inc. Licensed under the Apache License…"). GitHub reports it as `NOASSERTION`, and `packages/elements/package.json` has `license: null`. The published CLI `ai-elements@1.9.1` declares `"license": "Apache-2.0"` on npm. There is no NOTICE file (HTTP 404 at the tag). (b) AI Elements is **Apache-2.0, not MIT** like shadcn.

**Duty.** Apache-2.0 §4(a): include a copy of the licence (use Apache-2.0.txt). §4(b): the modified files (code-block, message, tool, conversation, reasoning) must carry prominent notices stating they were changed. §4(c): keep the Vercel copyright notice. MIT (shadcn): keep the copyright and permission notice.

## 4. curl_cffi 0.16.1: statically linked libcurl, BoringSSL, and more

**Evidence.** In the PyPI sdist (https://files.pythonhosted.org/packages/bb/df/8ef4b9a05139fdb6baf39ab44cc6529b91ef2425aab14d4f4a1dab940a56/curl_cffi-0.16.1.tar.gz), `Makefile:8-9` pins `VERSION := 2.1.1` (libcurl-impersonate) and `CURL_VERSION := curl-8_21_0`. In curl-impersonate v2.1.1 (https://github.com/lexiforest/curl-impersonate/archive/refs/tags/v2.1.1.tar.gz), `CMakeLists.txt:26-53` pins BoringSSL commit `156c7b75ae9b8c3b3f847acf264f17594c3859fb`, brotli 1.2.0, nghttp2 1.63.0, ngtcp2 1.20.0, nghttp3 1.15.0, zlib 1.3.1, zstd 1.5.7 and curl-8_21_0. `Makefile:10` pins libidn2 2.3.7. `CMakeLists.txt:69-74` turns USE_LIBIDN2 on by default on Linux. The image carries the wheel tagged `cp310-abi3-manylinux2014_x86_64`. A string scan of `curl_cffi/_wrapper.abi3.so` from `cseries:dev` shows build paths for every one of these: `build/deps/src/{boringssl,brotli,curl,libidn2,nghttp2,nghttp3,ngtcp2,zlib,zstd}`, plus `libidn2/unistring` and the banner `deflate 1.3.1`. Its only NEEDED libraries are libc, libpthread and ld-linux, so all of the above are linked statically.

**Surprise.** Besides curl and BoringSSL, the .so statically links brotli, nghttp2, ngtcp2, nghttp3, zlib, zstd and **libidn2 2.3.7 with its bundled libunistring subset (LGPL-3.0-or-later OR GPL-2.0-or-later)**. LGPL code is statically linked into a wheel that ships none of these licence texts.

| file | component | version | SPDX | URL fetched | status |
|---|---|---|---|---|---|
| curl_cffi-0.16.1.LICENSE | curl_cffi | 0.16.1 | MIT | https://raw.githubusercontent.com/lexiforest/curl_cffi/v0.16.1/LICENSE (byte-identical to sdist LICENSE) | verified |
| curl-impersonate-2.1.1.LICENSE | curl-impersonate (lexiforest) | v2.1.1 | MIT | https://raw.githubusercontent.com/lexiforest/curl-impersonate/v2.1.1/LICENSE (byte-identical to tag tarball) | verified |
| curl-8.21.0.LICENSE | curl / libcurl | 8.21.0 | curl | https://raw.githubusercontent.com/curl/curl/curl-8_21_0/COPYING | verified |
| boringssl-156c7b75ae9b.LICENSE | BoringSSL | commit 156c7b75ae9b8c3b3f847acf264f17594c3859fb (2026-07-08) | Apache-2.0 (the file also has a Go-licence section that, per its own text, covers TLS test-suite code not compiled into libcrypto/libssl) | https://raw.githubusercontent.com/google/boringssl/156c7b75ae9b8c3b3f847acf264f17594c3859fb/LICENSE | verified |
| brotli-1.2.0.LICENSE | brotli | 1.2.0 | MIT | https://raw.githubusercontent.com/google/brotli/v1.2.0/LICENSE | verified |
| nghttp2-1.63.0.LICENSE | nghttp2 | 1.63.0 | MIT | https://raw.githubusercontent.com/nghttp2/nghttp2/v1.63.0/COPYING | verified |
| ngtcp2-1.20.0.LICENSE | ngtcp2 | 1.20.0 | MIT | https://raw.githubusercontent.com/ngtcp2/ngtcp2/v1.20.0/COPYING | verified |
| nghttp3-1.15.0.LICENSE | nghttp3 | 1.15.0 | MIT | https://raw.githubusercontent.com/ngtcp2/nghttp3/v1.15.0/COPYING | verified |
| zlib-1.3.1.LICENSE | zlib | 1.3.1 | Zlib | https://raw.githubusercontent.com/madler/zlib/v1.3.1/LICENSE | verified |
| zstd-1.5.7.LICENSE, zstd-1.5.7.COPYING | zstd | 1.5.7 | BSD-3-Clause OR GPL-2.0-only | https://raw.githubusercontent.com/facebook/zstd/v1.5.7/LICENSE and …/COPYING | verified |
| libidn2-2.3.7.COPYING, .LICENSE-LGPL-3.0, .LICENSE-GPL-2.0, .LICENSE-Unicode | libidn2 (+ bundled unistring subset) | 2.3.7 | LGPL-3.0-or-later OR GPL-2.0-or-later (library); Unicode data under COPYING.unicode | https://ftp.gnu.org/gnu/libidn/libidn2-2.3.7.tar.gz (sha256 4c21a791b610b9519b9d0e12b8097bf2f359b12f8dd92647611a929e6bfd7d64); files extracted verbatim | verified |
| GPL-3.0.txt | GPL v3 text (LGPL-3.0 is written as additional permissions on top of GPL-3.0, so its text must travel with it) | — | GPL-3.0 | https://www.gnu.org/licenses/gpl-3.0.txt | verified |

**Duty.**

- curl, BSD-style: reproduce the curl copyright and permission notice.
- BoringSSL, Apache-2.0: include the licence. BoringSSL has no NOTICE file (404).
- MIT components: keep each copyright and permission notice.
- zstd: the BSD option requires reproducing its notice in documentation.
- libidn2 under LGPL-3.0: provide the LGPL and GPL texts, point to the source, and, because the library is statically linked, let users relink against a modified libidn2. The usual way is to offer the curl_cffi/curl-impersonate build inputs, which are public upstream. Taking the GPL-2.0-or-later option instead would extend GPL terms to the combined work. Chosen: LGPL-3.0-or-later (see NOTICE).

## 5. pytakumi 0.1.5: Takumi, its Rust crates and the font it embeds

Fetched 2026-10-19. pytakumi draws the connector pictures (server/connectors/picture.py); it replaced html2pic, pictex and skia-python, whose section this was.

**Evidence.** The image installs `pytakumi==0.1.5` (requirements.txt) from the cp314 manylinux_2_28 wheel: x86_64 sha256 3cbc197cc469074f33775cb04f7247883f25108450f1285527d25216034ab560, aarch64 sha256 c5049adc2460ed987db8102caac019142d2b2f1dc333d23507081f0b3ce4dbff, both matching the PyPI JSON digests. Its one native module links only glibc and libgcc_s (ldd in the image). The wheel carries a CycloneDX SBOM (`pytakumi-0.1.5.dist-info/sboms/pytakumi.cyclonedx.json`, cargo-cyclonedx 0.5.9), identical for both architectures, listing 171 crates as required (6 of them Takumi's own, vendored in the pytakumi sdist at Takumi 2.14.0) and 14 as build dependencies. The sdist (sha256 eaeb3e17fb0290864a72f49ef5174bc42a20a9cc74553c3c1f56d29c03acfc37) holds the source of the binding and of the vendored Takumi.

| file | component | version | SPDX | URL fetched | status |
|---|---|---|---|---|---|
| pytakumi-0.1.5.LICENSE-MIT, pytakumi-0.1.5.LICENSE-APACHE | pytakumi (unofficial Python binding of Takumi) | 0.1.5 | MIT OR Apache-2.0 | the wheel's own `pytakumi-0.1.5.dist-info/licenses/` | verified (from the shipped wheel) |
| takumi-2.14.0.LICENSE-MIT, takumi-2.14.0.LICENSE-APACHE | Takumi: takumi 2.14.0, takumi-core 0.25.0, takumi-html 0.3.4, takumi-raster 0.5.1, takumi-svg 0.3.22, takumi-bindings-common 0.0.0 | 2.14.0 | MIT OR Apache-2.0 | https://raw.githubusercontent.com/kane50613/takumi/takumi%402.14.0/LICENSE-MIT and …/LICENSE-APACHE | verified (byte-identical to `vendor/takumi/` in the pytakumi 0.1.5 sdist) |
| pytakumi-0.1.5-crates.txt | the 165 crates.io crates the SBOM lists as required | per crate | permissive, except cssparser 0.37.0, cssparser-macros 0.7.0, dtoa-short 0.3.5 and selectors 0.40.0 (MPL-2.0) | each `https://static.crates.io/crates/<name>/<name>-<version>.crate`, matching the sha256 in the sdist's Cargo.lock; the licence, copyright, notice, patents and authors files of each, identical texts grouped (the file's header says how) | verified (all 165 archives) |
| geist-1.5.0.OFL.txt | Geist (Latin subset, wght 300-800), embedded in the wheel's native module | 1.500 | OFL-1.1 | https://raw.githubusercontent.com/vercel/geist-font/1.5.0/OFL.txt | verified: the woff2 `vendor/takumi/assets/fonts/geist/geist-latin-wght-300-800.woff2` (sha256 d2f2dda36819f9a1ca3b780fcd324a37d77385b37653420f1599179c1695c355) is in both architectures' `.so` byte for byte; its name table reads "Version 1.500" and the copyright line this OFL.txt opens with |

**Crates with no licence file in the archive.** taffy 0.14.0 and wuff 0.2.8 (MIT): their LICENSE comes from the commit in each archive's `.cargo_vcs_info.json` (taffy 77f385683c1d698c91a23a259f87fdddf26925fb, wuff 0775526a3555e089d2fce140f755cb225e35cdc7). selectors 0.40.0 (MPL-2.0): the MPL-2.0 text. libwebp-sys 0.14.4 declares MIT for its own code and has no licence text in the archive or upstream at the packaged commit (3a40281fd97537b693174acb7375d64d3b471a56) (**unverified**: no upstream text exists); the libwebp C library it compiles in carries its COPYING (BSD-3-Clause) and PATENTS, both in the crate file.

**Note.** The SBOM's required list includes procedural-macro crates and their helpers, which run in the compiler and are not in the binary, and two crates for other systems (windows-link, redox_syscall). Their texts are carried anyway.

**Duty.** MIT, BSD, Zlib, ISC, BSL-1.0, Unicode-3.0, 0BSD: keep each notice and licence text (pytakumi-0.1.5-crates.txt). Apache-2.0: include the licence; no archive carries a NOTICE file. MPL-2.0 (four crates, compiled into an executable): inform recipients where the source is (NOTICE names the crates.io archives) and include the licence. OFL-1.1 (Geist): the copyright notice and licence travel with the font.

## 6. tokenizers 0.23.3

| file | component | version | SPDX | URL fetched | status |
|---|---|---|---|---|---|
| tokenizers-0.23.3.LICENSE | tokenizers (Hugging Face) | 0.23.3 | Apache-2.0 | https://raw.githubusercontent.com/huggingface/tokenizers/v0.23.3/LICENSE (no NOTICE at the tag: root and bindings/python both 404) | verified |

**Duty.** tokenizers, Apache-2.0: include the licence.

**The Rust crates in the wheel.** The wheel carries its own CycloneDX SBOM (`tokenizers-0.23.3.dist-info/sboms/tokenizers-python.cyclonedx.json`), which lists 127 crates, all under permissive licences. Where a crate offers Apache-2.0 we take it under Apache-2.0 (Apache-2.0.txt covers it), and where it offers the Unlicense we take that; none of the 127 crate archives from static.crates.io carries a NOTICE file. That leaves 19 crates whose own notice must be kept: 17 MIT-only, numpy (BSD-2-Clause) and unicode-ident (its Unicode-3.0 data licence). Their licence files, extracted from each `.crate` at the SBOM version, are in `tokenizers-0.23.3-crates/`. onig_sys 69.9.3 also builds the Oniguruma C library; its bundled `oniguruma/COPYING` is byte-identical to oniguruma-6.9.8.LICENSE. defmt-parser 1.0.0 ships no licence file and is MIT OR Apache-2.0, taken under Apache-2.0.

## 7. pgvector, age (FiloSottile), Apache AGE

| file | component | version | SPDX | URL fetched | status |
|---|---|---|---|---|---|
| pgvector-0.8.5.LICENSE | pgvector | 0.8.5 (pkg 0.8.5-1.pgdg12+1) | PostgreSQL | https://raw.githubusercontent.com/pgvector/pgvector/v0.8.5/LICENSE (byte-identical to the LICENSE in the pgdg orig tarball https://apt-archive.postgresql.org/pub/repos/apt/pool/main/p/pgvector/pgvector_0.8.5.orig.tar.gz) | verified |
| pgvector-0.8.5-1.pgdg12+1.debian-copyright | pgvector Debian packaging | 0.8.5-1.pgdg12+1 | PostgreSQL | `debian/copyright` from https://apt-archive.postgresql.org/pub/repos/apt/pool/main/p/pgvector/pgvector_0.8.5-1.pgdg12%2B1.debian.tar.xz | verified |
| apache-age-PG17-1.7.0-rc0.LICENSE | Apache AGE | PG17/v1.7.0-rc0 (pkg 1.7.0~rc0-1.pgdg12+1) | Apache-2.0 AND PostgreSQL (the file appends the PostgreSQL licence for PostgreSQL-derived code) | https://raw.githubusercontent.com/apache/age/PG17/v1.7.0-rc0/LICENSE (byte-identical to the pgdg orig tarball https://apt-archive.postgresql.org/pub/repos/apt/pool/main/p/postgresql-17-age/postgresql-17-age_1.7.0~rc0.orig.tar.gz) | verified (exact tag exists) |
| apache-age-PG17-1.7.0-rc0.NOTICE | Apache AGE NOTICE | same | (notice) | https://raw.githubusercontent.com/apache/age/PG17/v1.7.0-rc0/NOTICE (byte-identical to orig tarball) | verified |
| apache-age-1.7.0~rc0-1.pgdg12+1.debian-copyright | AGE Debian packaging | 1.7.0~rc0-1.pgdg12+1 | Apache-2.0 and PostgreSQL | `debian/copyright` from https://apt-archive.postgresql.org/pub/repos/apt/pool/main/p/postgresql-17-age/postgresql-17-age_1.7.0~rc0-1.pgdg12%2B1.debian.tar.xz | verified |
| age-1.3.2.LICENSE | age (Filippo Valsorda) **as shipped in the release tarball** | v1.3.2 | BSD-3-Clause (age) + BSD-3-Clause (Go Authors section appended) | `age/LICENSE` from https://github.com/FiloSottile/age/releases/download/v1.3.2/age-v1.3.2-linux-amd64.tar.gz (sha256 cbe24006…ac10). The image builds age from the module filippo.io/age v1.3.2 (h1:r6RSZLFS…C8c=, Dockerfile.linux `AGE_MODULE_SUM`) and writes this file the way age's release workflow does (`LICENSE` + `.github/workflows/LICENSE.suffix.txt`); `/usr/share/doc/age/LICENSE` in the built image is byte-identical to this file | verified |
| age-1.3.2.LICENSE.git-tag | age, git tag copy | v1.3.2 | BSD-3-Clause | https://raw.githubusercontent.com/FiloSottile/age/v1.3.2/LICENSE (a prefix of the release copy, without the Go Authors section) | verified |
| age-1.3.2-go-deps/* | Go toolchain and modules compiled into the age binary | go1.27.2; edwards25519 v1.2.0; hpke v0.4.0; nistec v0.0.4; x/crypto v0.55.0; x/sys v0.47.0; x/term v0.45.0 (from `go version -m` on the binary in the built image; the module versions and hashes are the ones the v1.3.2 release binary records) | BSD-3-Clause (+ Google PATENTS grants for go, x/crypto, x/sys, x/term) | https://raw.githubusercontent.com/golang/go/go1.27.2/{LICENSE,PATENTS} (byte-identical to the go1.27.0 texts); https://raw.githubusercontent.com/FiloSottile/{edwards25519/v1.2.0,hpke/v0.4.0,nistec/v0.0.4}/LICENSE; https://raw.githubusercontent.com/golang/{crypto/v0.55.0,sys/v0.47.0,term/v0.45.0}/{LICENSE,PATENTS} | verified |

**AGE NOTICE text (verbatim, for the NOTICE file):** see apache-age-PG17-1.7.0-rc0.NOTICE. It says "Apache AGE / Copyright 2023 The Apache Software Foundation. / This product includes software developed at The Apache Software Foundation (http://www.apache.org/). / Portions of Apache AGE were originally developed by Bitnine Co., Ltd. … Copyright 2019-2020 Bitnine Co., Ltd."

**Note on the AGE debian/copyright.** It also lists `src/backend/utils/load/libcsv.c` under LGPL-2.1 (Robert Gamble). Searching the 1.7.0~rc0 orig source tree for `libcsv|Robert Gamble|GNU Lesser` returns no hits, so that stanza is stale and does not apply to this version.

**Duty.**

- Apache AGE, Apache-2.0 §4(d): a redistribution must include the readable NOTICE contents in a NOTICE file, plus the licence. The PostgreSQL portion requires keeping its copyright paragraph and the two disclaimer paragraphs.
- pgvector: keep the PostgreSQL copyright and disclaimer paragraphs.
- age and Go: the BSD-3 binary clause requires reproducing each notice in documentation. The release LICENSE already merges age's and Go's notices. The PATENTS files are grants, not conditions.

## 8. tree-sitter grammars baked into the image

**Evidence.** Dockerfile.linux:130-139 calls `tree_sitter_language_pack.prefetch()` on the keys of `CHUNKABLE_NODE_TYPES` (brain/codesearch/chunker.py:46). requirements.txt caps the pack below 2 (`tree-sitter-language-pack>=0.7.0,<2`), and 1.29.0 is the newest release below 2.0.0, so the build installs 1.29.0. Running that build step on the image's base (python:3.14-slim-bookworm, the digest Dockerfile.linux pins) leaves exactly `libtree_sitter_go.so`, `libtree_sitter_javascript_orchard.so`, `libtree_sitter_python_orchard.so`, `libtree_sitter_rust_orchard.so`, `libtree_sitter_sql.so`, `libtree_sitter_tsx.so` and `libtree_sitter_typescript.so` under `tree-sitter-language-pack/v1.29.0/libs/`, beside the pack's `manifest.json`; the image carries that directory at `/usr/local/share/tree-sitter-language-pack/`. At 1.29.0 the pack builds javascript, python and rust from the grammar-orchard repositories (the `_orchard` file names are their C symbols) and sql from Goldziher/tree-sitter-sql. Each grammar's repo and rev come from `sources/language_definitions.json` at the pack's tag v1.29.0 (https://raw.githubusercontent.com/xberg-io/tree-sitter-language-pack/v1.29.0/sources/language_definitions.json). Each fetched LICENSE was checked against the sha256 recorded in that tag's `sources/grammar_notices.json`, and all seven match.

| file | grammar(s) | repo @ rev | SPDX | URL fetched | status |
|---|---|---|---|---|---|
| tree-sitter-grammars/tree-sitter-go-2346a3ab.LICENSE | go | tree-sitter/tree-sitter-go @ 2346a3ab1bb3857b48b29d779a1ef9799a248cd7 | MIT | https://raw.githubusercontent.com/tree-sitter/tree-sitter-go/2346a3ab1bb3857b48b29d779a1ef9799a248cd7/LICENSE | verified (sha matches pack) |
| tree-sitter-grammars/tree-sitter-javascript-orchard-c1cb2537.LICENSE | javascript (libtree_sitter_javascript_orchard.so) | grammar-orchard/tree-sitter-javascript-orchard @ c1cb25379be133c2ed7b34bf88680ee13136d09c | MIT | https://raw.githubusercontent.com/grammar-orchard/tree-sitter-javascript-orchard/c1cb25379be133c2ed7b34bf88680ee13136d09c/LICENSE | verified |
| tree-sitter-grammars/tree-sitter-python-orchard-6873541d.LICENSE | python (libtree_sitter_python_orchard.so) | grammar-orchard/tree-sitter-python-orchard @ 6873541d9c4a3a5139fed868e07fab7b7fcf0901 | MIT | https://raw.githubusercontent.com/grammar-orchard/tree-sitter-python-orchard/6873541d9c4a3a5139fed868e07fab7b7fcf0901/LICENSE | verified |
| tree-sitter-grammars/tree-sitter-rust-orchard-7d8120b8.LICENSE | rust (libtree_sitter_rust_orchard.so) | grammar-orchard/tree-sitter-rust-orchard @ 7d8120b8fd67c88f7fe0a3d45acf70f3d8080a53 | MIT | https://raw.githubusercontent.com/grammar-orchard/tree-sitter-rust-orchard/7d8120b8fd67c88f7fe0a3d45acf70f3d8080a53/LICENSE | verified |
| tree-sitter-grammars/tree-sitter-sql-1d5a9dd0.LICENSE | sql | Goldziher/tree-sitter-sql @ 1d5a9dd0b522c862ceb7aaff211299d07a4ec1a4 | MIT | https://raw.githubusercontent.com/Goldziher/tree-sitter-sql/1d5a9dd0b522c862ceb7aaff211299d07a4ec1a4/LICENSE | verified |
| tree-sitter-grammars/tree-sitter-typescript-75b3874e.LICENSE | typescript, tsx | tree-sitter/tree-sitter-typescript @ 75b3874edb2dc714fb1fd77a32013d0f8699989f | MIT | https://raw.githubusercontent.com/tree-sitter/tree-sitter-typescript/75b3874edb2dc714fb1fd77a32013d0f8699989f/LICENSE | verified |
| tree-sitter-grammars/tree-sitter-language-pack-1.29.0.LICENSE | the pack (Kreuzberg, Inc.) | xberg-io/tree-sitter-language-pack @ v1.29.0 | MIT | https://raw.githubusercontent.com/xberg-io/tree-sitter-language-pack/v1.29.0/LICENSE | verified (byte-identical to the LICENSE in the 1.29.0 wheel) |

**Duty.** MIT: keep each copyright and permission notice. The copyright holders are Max Brunsfeld (go, javascript, python, typescript), Maxim Sokolov (rust), and Derek Stride and Goldziher contributors (sql).

## 9. Inter 4.1 (the picture renderer's font)

Fetched 2026-10-19. Dockerfile.linux installs `InterVariable.ttf` at `/usr/local/share/cseries/fonts/` with its licence beside it, both fetched from the release tag and pinned by sha256. The file is byte-identical to `InterVariable.ttf` in the official release archive (https://github.com/rsms/inter/releases/download/v4.1/Inter-4.1.zip, sha256 9883fdd4a49d4fb66bd8177ba6625ef9a64aa45899767dde3d36aa425756b11e) and to the copy pictex 2.1.0 shipped, which the renderer drew in before (sha256 4989b125924991b90d05b2d16e0e388c48f7d5bb8b30539bbf9c755278d0ccaf; name table "Version 4.001").

| file | component | version | SPDX | URL fetched | status |
|---|---|---|---|---|---|
| inter-4.1.LICENSE.txt | Inter (InterVariable.ttf) | 4.1 (font revision 4.001) | OFL-1.1 | https://raw.githubusercontent.com/rsms/inter/v4.1/LICENSE.txt | verified (byte-identical to LICENSE.txt in the release archive) |

**Duty.** OFL-1.1: the copyright notice and the licence travel with the font (the image keeps the licence beside it, and here).

## 10. npm packages whose published tarball carries no licence file

All three declare MIT in package.json. The texts below come from the upstream repository at the commit npm records for that release (`npm view <pkg>@<version> gitHead`).

| file | package | version | SPDX | URL fetched | status |
|---|---|---|---|---|---|
| remark-math-6.0.0.LICENSE | remark-math | 6.0.0 | MIT | https://raw.githubusercontent.com/remarkjs/remark-math/d5d0660b150810a535bbb07eac6cc96a4510aa24/license | verified (release commit) |
| rehype-katex-7.0.1.LICENSE | rehype-katex | 7.0.1 | MIT | https://raw.githubusercontent.com/remarkjs/remark-math/88a9497e1ede93b958237c85edbf5651faeca7af/license | verified (release commit; same monorepo licence as remark-math) |
| react-remove-scroll-bar-2.3.8.LICENSE | react-remove-scroll-bar | 2.3.8 | MIT | https://raw.githubusercontent.com/theKashey/react-remove-scroll-bar/master/LICENSE | upstream later: the 2.3.8 release commit (b3b1287a) has no LICENSE file; the author (Anton Korzunov, the package.json author) added this MIT text afterwards |

## 11. webauthn 3.0.1 and the packages it brings (the owner's passkeys)

Fetched 2026-10-19. Each text is the licence file inside the wheel requirements.txt pins, copied byte for byte from its `.dist-info/licenses/` directory; each wheel's sha256 matched the digest PyPI publishes for it. cbor2 is the only one with compiled code; the texts in its x86_64 and arm64 wheels for cp314 are byte-identical (sha256 a6afd126…2fef).

| file | package | version | SPDX | wheel the text came from | status |
|---|---|---|---|---|---|
| webauthn-3.0.1.LICENSE | webauthn (Duo Labs) | 3.0.1 | BSD-3-Clause | https://files.pythonhosted.org/packages/ea/5e/cc651030a1d43010234247ab4361aac17276f62b185975100ba62aa00cf7/webauthn-3.0.1-py3-none-any.whl | verified |
| cbor2-6.1.5.LICENSE | cbor2 (Alex Grönholm) | 6.1.5 | MIT | https://files.pythonhosted.org/packages/e5/fa/5f9baeecf35db1d35ca5415dfa1e8656d656ccbbaca875e65d72df849f4e/cbor2-6.1.5-cp314-cp314-manylinux_2_28_x86_64.whl | verified |
| pyasn1-0.6.4.LICENSE | pyasn1 (Ilya Etingof) | 0.6.4 | BSD-2-Clause | https://files.pythonhosted.org/packages/9a/3b/6163796d69c3977d1e4287bea4a6979161cbbdd170ebb430511e8e1999ce/pyasn1-0.6.4-py3-none-any.whl | verified |
| pyasn1-modules-0.4.2.LICENSE | pyasn1-modules (Ilya Etingof) | 0.4.2 | BSD-2-Clause (the metadata says "BSD"; the text is the two-clause licence, byte-identical to pyasn1's) | https://files.pythonhosted.org/packages/47/8d/d529b5d697919ba8c11ad626e835d4039be708a35b0d22de83a269a6682c/pyasn1_modules-0.4.2-py3-none-any.whl | verified |
| pyOpenSSL-26.4.0.LICENSE | pyOpenSSL (the pyOpenSSL developers) | 26.4.0 | Apache-2.0 | https://files.pythonhosted.org/packages/51/ad/2cf6d3fa2fae5c79e1ed9960c0d42badd0f94d81dd12b50604cdc839e648/pyopenssl-26.4.0-py3-none-any.whl | verified |

**NOTICE.** pyOpenSSL is the one Apache-2.0 package here. Its wheel carries no NOTICE file, and https://raw.githubusercontent.com/pyca/pyopenssl/26.4.0/NOTICE answers 404, so there is no NOTICE text to carry; NOTICE records that.

**Duty.** BSD-2-Clause, BSD-3-Clause and MIT: keep the copyright notice and the licence text. Apache-2.0: include the licence.

## 12. The browser libraries vendored into the system apps (age-encryption, noble, scure, qrcode-generator)

Fetched 2026-10-20. Settings (system-apps/settings/vendor/) and Backups (system-apps/backups/vendor/) each carry the same age-encryption.js, one esbuild bundle of age-encryption and the five packages it uses (sha256 2097a8cf…eb27, pinned in each vendor/VERSIONS). Backups also carries qrcode-generator, byte-identical to dashboard/base/js/qrcode.js (sha256 6326a28e…7c95).

**Evidence.** Each npm text below was read from the package's own tarball (`npm pack <pkg>@<version>`), and each tarball's sha512 matched the integrity the registry publishes and the one vendor/VERSIONS records. Every text is byte-identical to the vendor/LICENSE-* copy beside the bundle. qrcode-generator's npm tarball carries no licence file; its text is the repository's LICENSE at the release tag `js1.4.4`, and that tag's js/qrcode.js is byte-identical to the npm 1.4.4 qrcode.js (sha256 18ae399f…1780). The vendored qrcode.js is that file with a four-line header comment added above it.

| file | package | version | SPDX | URL fetched | status |
|---|---|---|---|---|---|
| age-encryption-0.3.1.LICENSE | age-encryption (typage, the age authors) | 0.3.1 | BSD-3-Clause | https://registry.npmjs.org/age-encryption/-/age-encryption-0.3.1.tgz (package/LICENSE) | verified |
| noble-ciphers-2.4.0.LICENSE | @noble/ciphers (Paul Miller) | 2.4.0 | MIT | https://registry.npmjs.org/@noble/ciphers/-/ciphers-2.4.0.tgz | verified |
| noble-curves-2.4.0.LICENSE | @noble/curves (Paul Miller) | 2.4.0 | MIT | https://registry.npmjs.org/@noble/curves/-/curves-2.4.0.tgz | verified |
| noble-curves-2.0.1.LICENSE | @noble/curves, nested under @noble/post-quantum | 2.0.1 | MIT | https://registry.npmjs.org/@noble/curves/-/curves-2.0.1.tgz | verified |
| noble-hashes-2.4.0.LICENSE | @noble/hashes (Paul Miller) | 2.4.0 | MIT | https://registry.npmjs.org/@noble/hashes/-/hashes-2.4.0.tgz | verified |
| noble-hashes-2.0.1.LICENSE | @noble/hashes, nested under @noble/post-quantum | 2.0.1 | MIT | https://registry.npmjs.org/@noble/hashes/-/hashes-2.0.1.tgz | verified |
| noble-post-quantum-0.5.4.LICENSE | @noble/post-quantum (Paul Miller) | 0.5.4 | MIT | https://registry.npmjs.org/@noble/post-quantum/-/post-quantum-0.5.4.tgz | verified |
| scure-base-2.4.0.LICENSE | @scure/base (Paul Miller) | 2.4.0 | MIT | https://registry.npmjs.org/@scure/base/-/base-2.4.0.tgz | verified |
| qrcode-generator-1.4.4.LICENSE | qrcode-generator (Kazuhiko Arase) | 1.4.4 | MIT | https://raw.githubusercontent.com/kazuhikoarase/qrcode-generator/js1.4.4/LICENSE | verified (release tag) |

**Duty.** BSD-3-Clause and MIT: keep the copyright notice and the licence text with the copies. The texts are here and beside each bundle (vendor/LICENSE-*); the bundle keeps each package's own comments (esbuild --legal-comments=inline).

## 13. The Rust crates compiled into the kernel image's native wheels

Fetched 2026-12-18 with `scripts/crate_notices.py`. Seven wheels in the kernel image carry a native module built by maturin, and each carries a CycloneDX SBOM of the crates it was built from (`<name>-<version>.dist-info/sboms/*.cyclonedx.json`, cargo-cyclonedx), which is where the lists come from; none was typed by hand. The SBOM marks crates used only to build as `excluded`: they are not compiled in and are left out. Crates built from the wheel's own source are named in each file's header and covered by the wheel's own licence.

Each crate's archive was fetched from `https://static.crates.io/crates/<name>/<name>-<version>.crate` and its sha256 matched the one the crates.io index records for that version (the digest Cargo checks against Cargo.lock; the tool stops on a mismatch). The texts are the licence, copyright, notice, patents and authors files at the top of each archive, identical texts given once. An archive with no licence file takes the file from the crate's repository at the commit in its `.cargo_vcs_info.json` (tree-sitter-language-pack: jni, jni-macros, jni-sys-macros, rustls-platform-verifier-android, valuable; pydantic_core: wit-bindgen-rt), named as such in the file.

| file | wheel | crates.io crates | the wheel files read (sha256, x86_64 / aarch64) | MPL-2.0 only |
|---|---|---|---|---|
| tree-sitter-language-pack-1.29.0-crates.txt | tree-sitter-language-pack 1.29.0, cp311-abi3 manylinux_2_34 | 165 (+1 of its own, MIT) | 8860cba2de08869732bbf9fbd34193969d9970841b2cfd7f99e649c3ef02d32d / bd81702a79d292076a8a696e13bc82155f11cb893b7db51c9e072f0b9625eaf8 | option-ext 0.2.0 |
| hf-xet-1.8.2-crates.txt | hf-xet 1.8.2, cp38-abi3 manylinux2014 and manylinux_2_28 | 209 (+5 of its own, Apache-2.0; cpufeatures 0.2.17 on x86_64 only) | 37ca99065226ae1795d51108603d3b7822e2f95b6e643aa10a10ab59d0704802 / c2fa65c06d2f9c39083c2eb13b128d9c40f8ae4a40eb526eb7ae36dc18f8400e | colored 3.1.1, option-ext 0.2.0 |
| cryptography-50.0.2-crates.txt | cryptography 50.0.2, cp311-abi3 manylinux_2_28 | 25 (+7 of its own) | 4061c0079120205fb760c58acab6443e217307dcf05e3702cf970e0689972856 / f9f6143a8c75945eb960d9eb98905a441394abfa24afaae239d514ffb2586480 | none |
| jiter-0.19.0-crates.txt | jiter 0.19.0, cp314 manylinux2014 | 33 (+1 of its own) | def1f12b5cef4f53c30ec89d1644c6c5500b343f1ec5e9ac8010dad8c0a41d7b / 95b75f42a112e39ddd0b8683b4ccf6319a182460afdc4bb6828423eeeef97a6f | none |
| pydantic-core-2.50.5-crates.txt | pydantic_core 2.50.5, cp314 manylinux2014 | 97 (+1 of its own) | 88b543705849d0c59343f97c38296dbf59eb7b3c9565bd4fe1ed638ba38da5ed / 27bc22dc8d50335bc62296261a7dc4c2572149910ba7c274ef0f945b5be0d570 | none |
| rpds-py-2026.9.1-crates.txt | rpds-py 2026.9.1, cp314 manylinux_2_17 | 15 (+1 of its own) | eac2f5dbafd585dfe31f86a23ebf0d3ba480a9d49ebc87947267b5608d4ea0cd / 07deecbfce94c78473018bc7d10b337cc651d12df87a1eb2cb3e4024bc9c33d0 | none |
| watchfiles-1.3.0-crates.txt | watchfiles 1.3.0, cp310-abi3 manylinux_2_17 | 24 (+2 of its own) | b5768b49e426fd5b550b012c866db347cdf15c398ef98dc557b6e6b72fa74cd1 / 4af9c464d410e8c44b58ddf1cbec7c3a02c1cb2c6c80df9c74659ba2fbda0ab5 | none |
| fastuuid-0.14.0-crates.txt | fastuuid 0.14.0, cp314 manylinux_2_17 (no SBOM: the sdist's Cargo.lock, sha256 178947fc2f995b38497a74172adee64fdeb8b7ec18f2a5934d037641ba265d26 for the sdist) | 34 of the lock's 51 (+1 of its own) | a8a0dfea3972200f72d4c7df02c8ac70bad1bb4c58d7e0ec1e6f341679073a7f / aa75b6657ec129d0abded3bec745e6f7ab642e6dba3a5272a68247e85f5f316f | none |
| tiktoken-0.14.0-crates.txt | tiktoken 0.14.0, cp314 manylinux_2_28 (no SBOM and no Cargo.lock: worked out from the sdist's Cargo.toml, see below; sdist sha256 231dec90efcdccf1b565a1416107736f1e09b1a08fe736ef9d6363e626d03874) | 21 (+1 of its own) | e3442bbb2f0c588cec876061e37ae67b455b9df9978b003c8fe30e45f2ef5b42 / f702e0aeeb6506e57687e881c59e844ebe8f0a6a097ddafe20e3ab25f387be4e | none |

**Why these versions.** tree-sitter-language-pack is capped below 2 in requirements.txt and 1.29.0 is the newest release below 2.0.0 on PyPI (checked 2026-12-18); the others are the versions section 3 of THIRD-PARTY-NOTICES.md lists as installed, which are not pinned in requirements.txt (the packages come in through other packages). When section 3 is regenerated from a built image and one of these versions has moved, rerun the tool for it: `scripts/test_compiled_crate_notices.py` fails on a section 3 line whose version is not the file's.

**Dual-licensed crates with a copyleft option.** r-efi (MIT OR Apache-2.0 OR LGPL-2.1-or-later; in jiter, pydantic_core and tree-sitter-language-pack) is used under MIT, and self_cell 1.3.0 (Apache-2.0 OR GPL-2.0-only; in cryptography) under Apache-2.0; NOTICE says so.

**Duty.** Permissive crates (MIT, Apache-2.0, BSD-2/3-Clause, ISC, Zlib, Unicode-3.0, CDLA-Permissive-2.0, 0BSD, CC0-1.0, Unlicense, BSL-1.0, MIT-0): keep each notice and licence text, which the file does. MPL-2.0 (colored, option-ext; compiled into an executable): tell recipients where the source is, which NOTICE does with the crates.io archive URL, and include the licence text, which is in the file.

**cryptography's wheels.** The image installs the manylinux_2_34 wheels (x86_64 sha256 9dab55f57c74c3cad24c323bacbbd04be4705ba6eb0d92e920b1fc4837ed5079, aarch64 87e9ce85beb6b328ba370cc6e6aea483c92617b4c95b1d33a49297eb662bfb04; the x86_64 `_rust.abi3.so` is byte for byte the one in the image checked on 2026-12-18). The six Linux wheels PyPI has for 50.0.2 (manylinux2014, manylinux_2_28 and manylinux_2_34, both architectures) carry the same crate list in their SBOM (the file above was written from the manylinux_2_28 pair) and the same OpenSSL (section 14).

**fastuuid and tiktoken, which have no SBOM.** The tool reads Cargo.toml the way Cargo does for x86_64 and aarch64 Linux (normal dependencies only, the target conditions that hold there, the optional crates the features switch on; scripts/crate_closure.py). fastuuid's sdist carries Cargo.lock: its versions are the lock's, and the six crates its two binaries name in their panic and assert paths (once_cell 1.21.3, pyo3 0.26.0, pyo3-ffi 0.26.0, rand 0.8.5, sha1_smol 1.0.1, uuid 1.18.1) are at the lock's versions. tiktoken has no Cargo.lock in its sdist or in its repository at the 0.14.0 tag (checked on GitHub, 404), so the versions the wheel was built with are not recorded anywhere. The file is the closure of Cargo.toml's dependencies with the `python` feature setuptools-rust builds with, each crate at its newest release published before the wheel was uploaded (2026-08-17T19:48:31Z, the earliest of the wheel uploads; the same list comes out for any cut-off from that day's start), which is what Cargo takes with no lock. The two binaries name 11 crates with versions in their panic and assert paths (aho-corasick 1.1.5, bit-set 0.8.0, bit-vec 0.8.0, bstr 1.13.1, fancy-regex 0.19.0, memchr 2.8.3, once_cell 1.21.4, pyo3 0.29.2, pyo3-ffi 0.29.2, regex-automata 0.4.18, regex-syntax 0.8.11) and that rule gives all 11. The versions of the other 10 (heck, libc, proc-macro2, pyo3-macros, pyo3-macros-backend, quote, regex, rustc-hash, syn, unicode-ident) **cannot be read from the wheel** and are the rule's; the file's header says so. Their licences, read from the archives at the listed versions, are MIT OR Apache-2.0 (rustc-hash 2.1.3: Apache-2.0 OR MIT; unicode-ident 1.0.24 also Unicode-3.0).

**Not covered here.** The C libraries are section 14. A Cargo.lock for tiktoken 0.14.0 would settle the 10 unrecorded versions; if upstream publishes one, rerun the tool with it (`--cargo-lock`).

## 14. The C libraries compiled into the kernel image's native wheels

Fetched 2026-12-18. These wheels link their C libraries statically (readelf shows only glibc in each module's NEEDED list), so the libraries travel inside the wheel. Each version below was read from the wheel's own files or binaries where the artifact holds it; where it does not, the table says where it came from. The wheels are the ones the image installs: the x86_64 native modules of lxml, uvloop, httptools, PyNaCl, cffi, cryptography, tiktoken and fastuuid were compared by sha256 with the same files in the `cseries:mobile0120` image built on 2026-12-18 and are byte for byte identical; the aarch64 wheels are read for the same strings.

| component | compiled into | version | where the version was read | SPDX | text file |
|---|---|---|---|---|---|
| OpenSSL | cryptography 50.0.2 (`_rust.abi3.so`) | 4.0.3 | the wheel's `cryptography-50.0.2.dist-info/sboms/sbom.json` (openssl 4.0.3, purl, tarball sha256 325b5c806167c13b40b1ffeadfe0248197c00eccc4cf123ec1e28d2d2fd216d9, flags `no-shared no-module no-zlib no-comp no-apps`), and the string "OpenSSL 4.0.3 29 Sep 2026" in all six Linux wheels' modules; the tarball from https://github.com/openssl/openssl/releases/download/openssl-4.0.3/openssl-4.0.3.tar.gz has that sha256 and VERSION.dat 4.0.3, release date 29 Sep 2026 | Apache-2.0 | openssl-4.0.3.LICENSE (LICENSE.txt of the tarball) |
| libxml2 | lxml 6.2.1 (`etree`) | 2.14.6 | the string "21406" in the module (both architectures); `LIBXML_DOTTED_VERSION "2.14.6"` in the wheel's `lxml/includes/libxml/xmlversion.h`; lxml's `pyproject.toml` (sdist) sets `LIBXML2_VERSION = "2.14.6"` for the Linux wheels; https://download.gnome.org/sources/libxml2/2.14/libxml2-2.14.6.tar.xz, sha256 7ce458a0affeb83f0b55f1f4f9e0e55735dbfc1a9de124ee86fb4a66b597203a (lxml's own digest list) | MIT | libxml2-2.14.6.Copyright |
| libxslt, libexslt | lxml 6.2.1 | 1.1.43 (libexslt 0.8.24) | the string "10143" in the module; `LIBXSLT_DOTTED_VERSION "1.1.43"` and `LIBEXSLT_DOTTED_VERSION "0.8.24"` in the wheel's includes; lxml's `pyproject.toml` `LIBXSLT_VERSION = "1.1.43"`; https://download.gnome.org/sources/libxslt/1.1/libxslt-1.1.43.tar.xz, sha256 5a3d6b383ca5afc235b171118e90f5ff6aa27e9fea3303065231a6d403f0183a; lxml applies its own `libxslt-1.1.43-backport1.patch` (in the sdist) | MIT | libxslt-1.1.43.Copyright (libxslt and libexslt in one file) |
| zlib | lxml 6.2.1 | 1.4 | the banner "deflate 1.4 Copyright 1995-2026 Jean-loup Gailly and Mark Adler" in the module; `ZLIB_VERSION "1.4"` in the wheel's `lxml/includes/extlibs/zlib.h`; `ZLIB_VERSION = "1.4"` in `pyproject.toml`; https://zlib.net/zlib-1.4.tar.gz, sha256 02dd159783677a749c04adbdd02b55b8a2bcc7e054f51b76b549199a916ad584 | Zlib | zlib-1.4.LICENSE |
| libiconv | lxml 6.2.1 | 1.18 | the integer `_libiconv_version` = 0x112 in the module's dynamic symbols (1.18; both architectures); `LIBICONV_VERSION = "1.18"` in `pyproject.toml`; https://ftp.gnu.org/pub/gnu/libiconv/libiconv-1.18.tar.gz, sha256 3b08f5f4f9b4eb82f151a7040bfd6fe6c6fb922efe4b1659c66ea933276965e8; the library's file headers say LGPL version 2.1 or later and the README says the libraries are under LGPL, the iconv program under GPL | LGPL-2.1-or-later | libiconv-1.18.COPYING.LIB |
| libuv | uvloop 0.24.0 (`loop`) | 1.53.0 | the string "1.53.0" in the module (both architectures); `UV_VERSION_MAJOR/MINOR/PATCH` 1/53/0 in the sdist's `vendor/libuv/include/uv/version.h` | MIT (plus BSD-2-Clause `tree.h`, ISC `inet.c`, as its LICENSE-extra says) | libuv-1.53.0.LICENSE (LICENSE, LICENSE-extra and the two file headers) |
| llhttp | httptools 0.9.0 (`parser`) | 9.4.3 | the sdist's `vendor/llhttp/include/llhttp.h` (`LLHTTP_VERSION_MAJOR/MINOR/PATCH` 9/4/3) and the module's llhttp symbols; **the module stores no version string**; the wheel's own `dist-info/licenses/vendor/llhttp/LICENSE` is byte for byte the sdist's | MIT | llhttp-9.4.3.LICENSE |
| http-parser | httptools 0.9.0 (`url_parser`) | 2.9.4 | the sdist's `vendor/http-parser/http_parser.h` (`HTTP_PARSER_VERSION_MAJOR/MINOR/PATCH` 2/9/4) and the module's `http_parser_*` symbols; **no version string in the module**; the wheel's own licence copy is byte for byte the sdist's | MIT | http-parser-2.9.4.LICENSE-MIT |
| libsodium | PyNaCl 1.5.0 (`_sodium`) | 1.0.18 | the bundled tree in the sdist (`src/libsodium/configure.ac` `AC_INIT([libsodium],[1.0.18])`, its ChangeLog, and PyNaCl's CHANGELOG "Update libsodium to 1.0.18-stable"); the module's own build paths (`PyNaCl-1.5.0/src/libsodium/src/libsodium/...`) show it was built from that tree; **the module stores no version string** | ISC; scrypt code BSD-2-Clause (Colin Percival, Alexander Peslyak), Argon2 and BLAKE2 code CC0 1.0 | libsodium-1.0.18.LICENSE (LICENSE and the head of the four files that carry their own terms) |
| libffi | cffi 2.1.1 (`_cffi_backend`) | 3.4.6 | **not readable from the module** (libffi stores no version string). The release tag's CI workflow (`.github/workflows/ci.yaml` at v2.1.1) builds https://github.com/libffi/libffi/archive/v3.4.6.tar.gz from source with `--enable-shared=no --with-pic` and compiles with `-Dffi_call=cffistatic_ffi_call`; both architectures' modules carry the symbol `cffistatic_ffi_call`, so they were built by that step. The tarball's LICENSE is byte for byte the one at the v3.4.6 tag | MIT | libffi-3.4.6.LICENSE |

**Duty.** MIT, ISC, Zlib, BSD-2-Clause, Apache-2.0: keep the copyright and permission notices (the texts are here). libiconv under the LGPL-2.1-or-later is statically linked, so the recipient must be able to replace it: NOTICE gives the source tarball and says how lxml is rebuilt against another libiconv. CC0 code needs nothing of recipients; its dedication headers are in the libsodium file.

**Not covered.** The cryptography wheel carries only cryptography's own licences (LICENSE, LICENSE.APACHE, LICENSE.BSD); the OpenSSL text here comes from the OpenSSL tarball. The Debian packages of the same libraries (libffi8, libxml2, openssl in section 4 of THIRD-PARTY-NOTICES.md) are separate copies, not these.

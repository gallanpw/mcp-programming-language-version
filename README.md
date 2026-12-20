# mcp-programming-language-version

MCP server (Python, stdio) untuk cek versi bahasa pemrograman dan runtime, serta panduan upgrade.

## Tool

| Tool | Fungsi |
|---|---|
| `check_versions` | Versi terpasang, path, cara install, versi yang dipegang version manager, dan saran update (patch di jalur yang dipakai, LTS terbaru, rilis terbaru) |
| `check_project` | Versi Node, pnpm, dan Yarn yang diminta satu project, plus ketidakcocokan (CI, lockfile, Node) |
| `latest_version` | Versi rilis terbaru (dan LTS) dari internet |
| `upgrade_guide` | Perintah upgrade untuk Linux, macOS, atau Windows |

Server **tidak pernah menjalankan upgrade**. Perintah hanya dikembalikan sebagai teks.

Yang dicek:

- Runtime: Node.js, Bun, Deno, TypeScript, Python, Go, Rust, .NET, Java, Kotlin, Dart, Flutter, Lua, PHP, Ruby, GCC, Perl.
- Package manager: npm, pnpm, Yarn, pip, uv, Cargo, Maven, Gradle, LuaRocks, Composer, RubyGems, Bundler.
- Version manager: fnm, nvm, Corepack, uv, rustup, dotnetup, SDKMAN!, FVM, rbenv.

Tiap tool punya `origin`. Untuk paket apt, `origin` dibaca dari log apt: ikut instalasi Linux, dipasang lewat perintah tertentu, atau ikut otomatis sebagai dependensi. Untuk Homebrew dibaca dari `INSTALL_RECEIPT.json`: dipasang user atau ikut sebagai dependensi. Paket apt atau formula Homebrew yang hanya dependensi tidak disarankan untuk dihapus.

Khusus macOS:

- `/usr/bin/java` hanya stub. Yang dilaporkan JDK di belakangnya (`JAVA_HOME`, lalu `java_home`), dan JDK lain ikut didaftar.
- `/usr/bin/gcc` sebenarnya Apple clang dan diberi catatan.
- Ruby dan pip bawaan tidak disarankan untuk diubah. Kalau rbenv terpasang, Ruby disarankan lewat `rbenv install` dan hanya versi yang sudah bisa dibuat ruby-build yang ditawarkan; Ruby Apple tetap dicatat sebagai salinan lain.
- Untuk formula Homebrew, saran update mengikuti versi yang sudah ada di Homebrew (`brew info`, tanpa auto-update).
- Go, JDK, Python.org, dan .NET dari installer `.pkg` dikenali lewat receipt di `/var/db/receipts`. Saran update-nya mengunduh `.pkg` baru, bukan `tar.gz`.
- Tool dari skrip curl resmi (uv lewat `uv-receipt.json`, rustup, dotnetup) diberi `origin` sesuai. Toolchain Rust yang mengikuti channel `stable` disarankan `rustup update stable`.
- `warnings` melaporkan sisa: link rusak di `/usr/local/bin` dan receipt installer yang programnya sudah hilang, lengkap dengan perintah `sudo rm` dan `sudo pkgutil --forget` (hanya teks).

`check_versions` juga memberi perintah hapus versi lama (`cleanup` dan `remove_old`). Server tidak pernah menjalankannya.

pnpm dan Yarn lewat Corepack juga terbaca, walaupun perintahnya tidak ada di PATH (Linux, macOS, Windows).

Version manager yang diutamakan: fnm, uv, SDKMAN!, dotnetup, rustup, rbenv.

## Pasang di Claude Code

```bash
claude mcp add --scope user programming-language-version -- \
  uv run --directory ~/ZonaDataGallan/mcp-programming-language-version mcp-programming-language-version
```

Contoh pertanyaan: "cek semua versi bahasa di laptopku", "cara upgrade Go ke versi terbaru".

## Test

```bash
uv run pytest
```

## Menambah bahasa

1. `detect.py`: tambah entri di `TOOLS`.
2. `latest.py`: tambah sumber versi.
3. `upgrade.py`: tambah perintah upgrade.
4. `server.py`: tambah nama di `ToolName`.

## Batasan

- Diuji di Linux (Debian) dan macOS 15 (Apple Silicon). Deteksi di macOS sudah dicoba di mesinnya, perintah upgrade belum dijalankan. Windows belum dicoba di mesinnya.
- Upgrade JDK installer di macOS (Oracle, Temurin `.pkg`) disarankan lewat cask Temurin.
- Versi Python, PHP, dan jalur rilis Java diambil dari endoflife.date (pihak ketiga).
- Bun, Deno, Rust, nvm, dan LuaRocks hanya menyarankan rilis terbaru. GCC dan Perl tidak dicek karena mengikuti OS.
- API GitHub (nvm, Bun, LuaRocks) membatasi 60 request per jam tanpa token.

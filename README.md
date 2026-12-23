# Dornix Editor (ded)

[![tests](https://github.com/mapletale/dornix-editor/actions/workflows/tests.yml/badge.svg)](https://github.com/mapletale/dornix-editor/actions/workflows/tests.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A fast text editor for the terminal: an F10 menu, a function key bar, stream and
rectangular blocks, box drawing with line-art characters, paragraph formatting,
spell checking, syntax highlighting, macros, bookmarks, multiple windows and proper
Cyrillic and Unicode support in any encoding.
Written in Python (curses); the only dependency is spylls (Hunspell in pure Python).

## Installation

```sh
pipx install git+https://github.com/mapletale/dornix-editor.git
# or
pip install --user git+https://github.com/mapletale/dornix-editor.git
# or from a cloned checkout
pip install .
```

To update to the latest version:

```sh
pipx install --force git+https://github.com/mapletale/dornix-editor.git
# or
pip install --user -U git+https://github.com/mapletale/dornix-editor.git
```

After installation the editor is started with the `ded` command:

```sh
ded                      # empty document
ded letter.txt           # open (or create) a file
ded a.txt b.txt          # several windows
ded report.txt +120      # jump straight to line 120 (or report.txt:120)
ded -e cp866 old.txt     # force an encoding
ded -d old.txt new.txt   # compare two files side by side
ded docs                 # choose a file in a folder
```

Requires Python 3.8+. On Windows, `windows-curses` is installed automatically.

## Where it runs

Every change is tested automatically on GitHub (the Actions tab) on Linux, macOS and
Windows with Python 3.8–3.13, including inside a real pseudo-terminal and a real Windows console.

- **Linux**: any terminal: GNOME Terminal, Konsole, xterm, tmux, screen, the Linux console, over ssh.
- **macOS**: Terminal and iTerm2. For Alt shortcuts to work, enable "Use Option as Meta key"
  (Terminal → Settings → Profiles → Keyboard).
- **Windows**: Windows Terminal and the classic console. The system clipboard is used. The Windows
  console cannot send Alt+= and Alt+/, so the calculator is also on Ctrl+F9 and word completion
  on Alt+→. Ctrl+Shift+arrows and Alt+Shift+arrows (column block) are supported but have not yet
  been tried on a physical Windows keyboard; please report any problems.

## Features

- **Interface languages**: English by default; Russian and French in
  View → Language. The choice is remembered.
- **Cursor**: a steady block by default. Change it in View → Cursor shape: blinking block,
  underline, bar or the terminal's own. Works in the Linux console too.
- **Looks the same everywhere**: frames and icons use only characters available in every
  terminal and font (the CP437/DOS set), so the window looks the same in xterm, GNOME,
  Konsole, Windows Terminal, macOS and the Linux console. On narrow screens the menu, status
  line and drop-down lists shrink instead of breaking; without colors it uses reverse video.

- **Menu** (F10 or Alt+letter in any keyboard layout) and an F1…F10 hint bar, in the style of
  classic DOS word processors.
- **Cyrillic and Unicode**: Russian input, wide characters (Chinese, Japanese), diacritics.
  If the system has no UTF-8 locale configured, the editor enables one itself, so text is never garbled.
- **Encodings**: UTF-8, UTF-8 with BOM, Windows-1251, Windows-1252, KOI8-R, CP866 (DOS), UTF-16,
  ISO-8859-5 are detected automatically and saved as they were; a file can be reloaded or saved in
  another encoding. LF/CRLF line endings are preserved, and unreadable bytes are written back unchanged.
- **Blocks**: Shift+arrows for a stream block, Alt+Shift+arrows for a rectangular (column) one;
  copy/cut/paste, indent with Tab/Shift+Tab, change case, sort,
  write a block to a file and insert a file.
- **Box drawing** (F4): arrows draw single or double lines, junctions
  (┼ ╬ ╪ ╫ …) are joined automatically, and there is an eraser. Ctrl+B draws a box around the
  selected rectangle. Ctrl+T opens a symbol table (line art, « » № — and so on).
- **Formatting**: fill a paragraph to the right margin (F9) or justify it (Shift+F9), align
  lines left/center/right/justified, auto wrap while typing, auto indent.
- **Find and replace**: case sensitivity, whole words, regular expressions, backwards, replace
  with confirmation or all at once, search history. With several lines selected, only the block is changed.
- **Windows**: any number of files (Alt+1…9, F6, list with Alt+0), split screen (Ctrl+\\).
- **Undo/redo** without limits within a session, undo by words.
- **Mouse**: place the cursor, drag to select, double-click a word, wheel, click the menu.
- **System clipboard** (Windows API, wl-copy, xclip, xsel, pbcopy, and OSC 52 over ssh) and
  pasting from the terminal without a "staircase" of indents (bracketed paste).
- **Reliability**: saving goes through a temporary file (no data loss on a crash), file
  permissions are kept, optional backup copy `file~`; on a crash unsaved text is written to
  `file.ded-recover`. If the terminal window is closed, unsaved text is offered back on the next start.
  Writable files in protected folders can be saved too. Recent files and the cursor position in each are remembered.
- **Spell checking** (English, Russian, French): mistakes are underlined as you type,
  Ctrl+F7 walks through them with suggestions, "Ignore all" and a personal dictionary.
  Hunspell dictionaries are bundled; LibreOffice/hunspell dictionaries installed on the system are used if present.
- **Syntax highlighting**: Python, C/C++/C#/Java/JS/TS/Go/Rust/PHP, Shell, JSON, YAML,
  INI/TOML, Markdown, HTML/XML, SQL, chosen by extension or the `#!` first line.
- **Soft wrap to the window width** (Alt+Z): long paragraphs are visible in full; the file itself does not change.
- **Macros**: Alt+M starts/stops recording, Alt+P plays it back (or N times from the menu). A macro stops
  when its search finds nothing, or when you press Esc.
- **Bookmarks**: Ctrl+F2 sets/removes one, Alt+PgDn/Alt+PgUp jumps between them, plus a bookmark
  list across all windows. Bookmarks move with their lines and are remembered with the file.
- **Find in all windows** with a list of results.
- **Export** to HTML, RTF, DOCX, PDF (PDF needs LibreOffice) and **printing** (Ctrl+P, via CUPS).
- **Session and autosave**: started without arguments, ded reopens the files of the last session;
  unsaved text is copied to a backup every 20 seconds and offered back after a crash.
- **External changes**: if another program changes the file, it is reloaded
  (or ded asks, if you have unsaved edits). Saving never silently overwrites such changes.
- **Custom key bindings**: Tools → Key bindings opens `keys.json`; after saving it
  (F2) the new keys work immediately.
- **About**: version and system information (OS, kernel, CPU, memory, terminal, locale).
- **AutoCorrect while typing**, as in Word: `--` and ` - ` become a dash, quotes become “curly”
  (or «guillemets» in Russian text), common typos are fixed (teh → the),
  and sentences start with a capital letter. Ctrl+Z right after a correction undoes it.
  Works only in text for people (new documents, `.txt`, files without an extension), not in code or settings
  files; View → Syntax language → Plain text turns it on for any other file. Edit your own list in Format → AutoCorrect dictionary.
- **Date and time** with F5; a file that starts with `.LOG` gets a timestamp appended every time
  it is opened, a diary just like in Windows Notepad.
- **Back to last edit** (Shift+F5, as in Word): the editor remembers where you made recent changes.
- **Clipboard history** (Alt+Ins): paste any of the last 20 copied items.
- **Ruler** (View → Ruler): columns, tab stops and the right margin.
- **Calculator** (Alt+= or Ctrl+F9): type `12*3+4 =` and press Alt+=; the answer goes after the "=",
  or select an expression. **Add up numbers in block** (Tools): select a column of numbers
  (Alt+Shift+arrows) to get the sum, average, minimum and maximum; the total can be inserted below the column.
  Percent works as on a pocket calculator: `200+10%` is 220.
  Without an expression Alt+= opens a calculator window with buttons for the mouse and the keyboard.
- **Word completion** (Alt+/, Alt+→ or Ctrl+Space): words from open documents; press again for the next match.
- **Invisible characters** (Ctrl+F8 or View → Show invisible characters), like ¶ in Word: `·` space,
  `→` tab, `°` no-break and other unusual spaces, `¶` line end, and the status bar shows the code of the
  character under the cursor. Zero-width and direction marks (ZWSP, ZWJ, LRM/RLM, BOM, soft hyphen)
  are always shown as `♦`, so they can never hide in the text.
- **"Fake bold" text from chats** (letters like 𝗪𝗵𝗮𝘁 from the Mathematical Alphanumeric block, which
  chat apps and social networks use for bold and italic) is shown as ordinary letters in an accent color,
  so it never overlaps on terminals whose fonts lack those glyphs. The file is not changed;
  Format → Convert styled letters to plain turns them into ordinary letters for real.
- **No bold font by default**: accents use brighter colors, because many terminals draw bold text wider
  or smeared. View → Bold fonts turns it back on.
- **Show only lines with a word** (Ctrl+U): everything else is hidden for a while, you edit what was
  found, and Esc brings the whole text back. Commands touch only the lines you see, so you can replace,
  copy or delete across them without harming the hidden ones.
- **Folding** (Alt+-, all at once with Alt+Shift+-): sections under headings in prose and Markdown,
  indented parts in code. A folded section moves, copies and deletes as one line.
- **Deleted text** (Shift+F8): a list of deleted lines and blocks. Put any of them back at the cursor
  without undoing the edits made since. The list lives until the editor is closed.
- **Comparing two texts** (Window → Compare two texts, or `ded -d old.txt new.txt`): side by side, similar
  lines opposite each other, changed words highlighted, long lines wrapped. Enter goes to that place in the editor.
- **Journal of files** (File → Journal of files): what you saved, day by day, with the time of the first and
  last save. Enter opens the file again where you left it; type `22.12` or part of a name to filter.
  It is **off by default**: turn it on in Tools → Switch features on and off. See [Privacy](#privacy).
- **Switch off what you do not need**: Tools → Switch features on and off. A feature that is off
  disappears from the menus and frees its keys.
- **Hex view** (Ctrl+F3), like F3 in Norton Commander/Far: go to offset, search for
  text or bytes; binary files offer to open this way.
- **Reading mode for books**: FB2, FB2.ZIP, EPUB, DOCX and ODT files open as books, and any text,
  HTML or Markdown file can be read with Shift+F3 (File → Read as book, or `ded -r file`).
  Two-page spread on wide screens, one page on narrow ones; chapters start on a new page,
  verse, epigraphs and scene breaks are kept, pictures are left out without gaps. Tab shows the
  contents, `/` searches, G goes to a page or percent, J justifies lines, and the place in every
  book is remembered. Old Russian encodings (Windows-1251, KOI8-R, CP866) work in FB2 and TXT.
  The file is never changed.
- **Themes**: modern dark, classic blue, light, terminal colors.
  Works in both 256-color and 8-color terminals (including the Linux console).

## Main keys

| Key | Action | Key | Action |
|---|---|---|---|
| F1 | help | F6 / Shift+F6 | next / previous window |
| F2, Ctrl+S | save | F7, Ctrl+F | find |
| Shift+F2 | save as | Shift+F7, Ctrl+L | find next |
| F3, Ctrl+O | open | Ctrl+R | replace |
| F4 | box drawing | F8, Ctrl+K | delete line |
| Ctrl+G | go to line | F9 / Shift+F9 | format / justify paragraph |
| F10 | menu | Alt+X, Ctrl+Q | exit |
| Ctrl+Z / Ctrl+Y | undo / redo | Ctrl+C / X / V | copy / cut / paste |
| Ctrl+D | duplicate line | Alt+↑ / Alt+↓ | move line |
| Ctrl+A | select all | Ins | insert / overwrite |
| Ctrl+N / Ctrl+W | new / close window | Ctrl+] | matching bracket |
| Ctrl+F7 | spelling | Alt+Z | soft wrap |
| Alt+M / Alt+P | record / play macro | Ctrl+F2 | bookmark |
| Alt+PgDn / Alt+PgUp | next / previous bookmark | Ctrl+P | print |
| F5 | date and time | Shift+F5 | back to last edit |
| Alt+Ins | clipboard history | Alt+/ | complete word |
| Alt+= / Ctrl+F9 | calculator | Ctrl+F3 | hex view |
| Ctrl+F8 | show invisible characters | Shift+F3 | read as a book |
| Ctrl+U | show only lines with a word | Shift+F8 | deleted text |
| Alt+- | fold / open section | Alt+Shift+- | fold / open all sections |

The full list is available with F1 inside the editor.

## Settings

Stored in `~/.config/ded/config.json` (on Windows, `%APPDATA%\ded`) and changed from the
View and Format menus: language (`"language": "en" | "ru" | "fr"`), cursor shape (`"cursor"`),
theme, line numbers, tab width, right margin, auto wrap, AutoCorrect (`"autocorrect"`),
ruler (`"ruler"`), optional features (`"filter"`, `"folding"`, `"trash"`, `"compare"`,
`"calc_buttons"`, `"journal"`), date format for F5 (`"date_format"`, default `"%H:%M %d.%m.%Y"`) and more.

## Privacy

ded has no telemetry and never uses the network. It remembers recent files, cursor positions, bookmarks and
search history in `state.json` next to the settings, and keeps autosaved copies of unsaved text.

The journal of files, when you turn it on, adds the time and the full path of every file you save. It never
stores the text.

- It is kept in `~/.local/state/ded/journal/` (Windows: `%LOCALAPPDATA%\ded\journal`), one text file per
  month. On Linux and macOS only your user can read it. Files older than a year are deleted.
- Temporary files, git commit messages and ded's own files are never recorded. Add your own folders to
  `journal_exclude` in the settings file, for example `"journal_exclude": ["~/private"]`.
- Del in the journal deletes one day or everything. When you turn the journal off, ded asks whether to delete
  what was collected. Other ded windows that are already open keep their setting until they are restarted.

## Development

```sh
pip install -e . pytest
pytest
```

## License

Dornix Editor is open source under the [MIT License](LICENSE).
The bundled Hunspell dictionaries in `ded/dicts` keep their own licenses
(see the `*.LICENSE` file next to each dictionary): English from SCOWL,
French under MPL 2.0, Russian under a BSD-style license by Alexander Lebedev.

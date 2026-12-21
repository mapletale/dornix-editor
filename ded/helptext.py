"""Текст справки (F1) на трёх языках."""

HELP_EN = """\
## ded - a console text editor in the spirit of Lexicon

## Function keys
  F1          this help                 F6 / Shift+F6   next / previous window
  F2, Ctrl+S  save                      F7, Ctrl+F      find
  Shift+F2    save as...                Shift+F7, Ctrl+L  find next
  F3, Ctrl+O  open file                 Alt+F7          find previous
  F4          frame drawing mode        F8, Ctrl+K      delete line
  F5, Ctrl+G  go to line                F9              format paragraph
  F10         menu                      Shift+F9        justify paragraph
  F12         other half of the screen  Ctrl+\\          split screen

## Menu
  F10 or Alt+letter: Alt+F File, Alt+E Edit, Alt+S Search, Alt+B Block,
  Alt+O Format, Alt+V View, Alt+W Window, Alt+H Help.
  The highlighted letter works too, in any keyboard layout.

## Moving
  Arrows, Home/End, PgUp/PgDn    - as usual (Home: to indent, then to column 1)
  Ctrl+Left/Right                - by words
  Ctrl+Up/Down                   - by paragraphs
  Ctrl+Home/End, Ctrl+PgUp/PgDn  - start / end of text
  Ctrl+]                         - matching bracket

## Blocks (selection)
  Shift+arrows/Home/End/PgUp/PgDn - normal (stream) block
  Alt+Shift+arrows                - rectangular (column) block
  Alt+C                           - switch block type
  Ctrl+A                          - select all
  Mouse: click, drag, double click selects a word
  Tab / Shift+Tab                 - indent / unindent selected lines

## Editing
  Ctrl+Z / Ctrl+Y          - undo / redo (unlimited within a session)
  Ctrl+C, Ctrl+X, Ctrl+V   - copy, cut, paste
  Ctrl+Ins, Shift+Del, Shift+Ins - the same, old style
  Ctrl+D                   - duplicate line / block
  Alt+Up / Alt+Down        - move line (block of lines)
  Alt+Backspace, Ctrl+Del  - delete word left / right
  Ctrl+E                   - delete to end of line
  Ins                      - insert / overwrite
  Ctrl+T                   - symbol table (box drawing, quotes, etc.)
  Alt+U / Alt+L / Alt+T    - UPPER / lower / Title Case
  Ctrl+B                   - box around the selected rectangle

## Frame drawing (F4)
  Arrows draw a line; crossings are joined automatically.
  Tab - change the pen: single -> double -> eraser.
  Shift+arrows - move without drawing.
  Printable characters - labels (overwrite mode). Esc or F4 - exit.

## Windows
  Ctrl+N - new, Ctrl+W - close, Alt+1...Alt+9 - window by number,
  Alt+0 - list of windows. Ctrl+\\ splits the screen, F12 - jump between halves.

## Find and replace
  Match case, whole words, regular expressions
  (\\1, \\g<name> in the replacement). Replace with confirmation or all at once.

## Encodings
  UTF-8, Windows-1251, KOI8-R, CP866 (DOS), UTF-16 etc. are detected
  automatically. File -> Encoding: reload as another or save as another.
  Line endings (LF / CRLF) are kept as they were.

## Settings
  View -> Language: English, Russian, French. View -> Cursor shape.
  Settings file: ~/.config/ded/config.json

## Exit
  Alt+X or Ctrl+Q. Unsaved changes are never lost without asking.
"""

HELP_RU = """\
## ded - консольный редактор в духе "Лексикона"

## Функциональные клавиши
  F1          эта справка               F6 / Shift+F6   след./пред. окно
  F2, Ctrl+S  сохранить                 F7, Ctrl+F      поиск
  Shift+F2    сохранить как...          Shift+F7, Ctrl+L  искать дальше
  F3, Ctrl+O  открыть файл              Alt+F7          искать назад
  F4          режим рисования рамок     F8, Ctrl+K      удалить строку
  F5, Ctrl+G  перейти к строке          F9              форматировать абзац
  F10         меню                      Shift+F9        абзац по ширине
  F12         другая половина экрана    Ctrl+\\          разделить экран

## Меню
  F10 или Alt+буква: Alt+Ф Файл, Alt+П Правка, Alt+О Поиск, Alt+Б Блок,
  Alt+Р Формат, Alt+В Вид, Alt+К Окна, Alt+С Справка.
  Работает в любой раскладке; английские Alt+F, Alt+E ... тоже работают.

## Перемещение
  Стрелки, Home/End, PgUp/PgDn     - как обычно (Home: к отступу, затем к началу)
  Ctrl+стрелки влево/вправо        - по словам
  Ctrl+стрелки вверх/вниз          - по абзацам
  Ctrl+Home/End, Ctrl+PgUp/PgDn    - начало/конец текста
  Ctrl+]                           - к парной скобке

## Выделение (блоки)
  Shift+стрелки/Home/End/PgUp/PgDn - обычный (потоковый) блок
  Alt+Shift+стрелки                - прямоугольный (колонный) блок
  Alt+C                            - переключить тип блока
  Ctrl+A                           - выделить всё
  Мышь: щелчок, протяжка, двойной щелчок по слову
  Tab / Shift+Tab                  - сдвинуть выделенные строки

## Правка
  Ctrl+Z / Ctrl+Y          - отменить / повторить (без ограничений в сеансе)
  Ctrl+C, Ctrl+X, Ctrl+V   - копировать, вырезать, вставить
  Ctrl+Ins, Shift+Del, Shift+Ins - то же по-старинке
  Ctrl+D                   - дублировать строку / блок
  Alt+вверх / Alt+вниз     - переместить строку (блок строк)
  Alt+Backspace, Ctrl+Del  - удалить слово слева / справа
  Ctrl+E                   - удалить до конца строки
  Ins                      - вставка / замена
  Ctrl+T                   - таблица символов (псевдографика, кавычки, № ...)
  Alt+U / Alt+L / Alt+T    - ВЕРХНИЙ / нижний / Каждое Слово
  Ctrl+B                   - рамка вокруг выделенного прямоугольника

## Рисование рамок (F4)
  Стрелки рисуют линию, пересечения соединяются сами.
  Tab - сменить перо: одинарная -> двойная -> ластик.
  Shift+стрелки - передвинуться, не рисуя.
  Печатные символы - подписи (режим замены). Esc или F4 - выход.

## Окна
  Ctrl+N - новое, Ctrl+W - закрыть, Alt+1...Alt+9 - окно по номеру,
  Alt+0 - список окон. Ctrl+\\ делит экран пополам, F12 - переход.

## Поиск и замена
  Поддерживаются регистр, целые слова, регулярные выражения
  (в замене можно \\1, \\g<имя>). Замена с подтверждением или "все сразу".

## Кодировки
  UTF-8, Windows-1251, KOI8-R, CP866 (DOS), UTF-16 и др. определяются
  автоматически. Файл -> Кодировка: перечитать в другой или сохранить в другой.
  Концы строк (LF / CRLF) сохраняются как были.

## Настройки
  Вид -> Язык: English, Русский, Français. Вид -> Форма курсора.
  Файл настроек: ~/.config/ded/config.json

## Выход
  Alt+X или Ctrl+Q. Несохранённые изменения не потеряются без вопроса.
"""

HELP_FR = """\
## ded - un éditeur de texte console dans l'esprit de Lexicon

## Touches de fonction
  F1          cette aide                F6 / Maj+F6     fenêtre suivante / préc.
  F2, Ctrl+S  enregistrer               F7, Ctrl+F      rechercher
  Maj+F2      enregistrer sous...       Maj+F7, Ctrl+L  occurrence suivante
  F3, Ctrl+O  ouvrir un fichier         Alt+F7          occurrence précédente
  F4          dessin de cadres          F8, Ctrl+K      supprimer la ligne
  F5, Ctrl+G  aller à la ligne          F9              formater le paragraphe
  F10         menu                      Maj+F9          justifier le paragraphe
  F12         autre moitié de l'écran   Ctrl+\\          diviser l'écran

## Menu
  F10 ou Alt+lettre (la lettre en surbrillance), dans toute disposition de clavier.
  Les lettres anglaises fonctionnent aussi : Alt+F, Alt+E, Alt+S, Alt+B,
  Alt+O, Alt+V, Alt+W, Alt+H.

## Déplacement
  Flèches, Début/Fin, PgPréc/PgSuiv - comme d'habitude
  Ctrl+Gauche/Droite               - par mots
  Ctrl+Haut/Bas                    - par paragraphes
  Ctrl+Début/Fin                   - début / fin du texte
  Ctrl+]                           - parenthèse correspondante

## Blocs (sélection)
  Maj+flèches/Début/Fin/PgPréc/PgSuiv - bloc normal
  Alt+Maj+flèches                     - bloc rectangulaire (colonne)
  Alt+C                               - changer le type de bloc
  Ctrl+A                              - tout sélectionner
  Souris : clic, glisser, double-clic sur un mot
  Tab / Maj+Tab                       - décaler les lignes sélectionnées

## Édition
  Ctrl+Z / Ctrl+Y          - annuler / rétablir (sans limite)
  Ctrl+C, Ctrl+X, Ctrl+V   - copier, couper, coller
  Ctrl+Ins, Maj+Suppr, Maj+Ins - la même chose, à l'ancienne
  Ctrl+D                   - dupliquer la ligne / le bloc
  Alt+Haut / Alt+Bas       - déplacer la ligne
  Alt+Retour, Ctrl+Suppr   - supprimer le mot à gauche / à droite
  Ctrl+E                   - supprimer jusqu'à la fin de la ligne
  Ins                      - insertion / remplacement
  Ctrl+T                   - table des symboles
  Alt+U / Alt+L / Alt+T    - MAJUSCULES / minuscules / Initiales
  Ctrl+B                   - cadre autour du rectangle sélectionné

## Dessin de cadres (F4)
  Les flèches tracent un trait ; les croisements se raccordent seuls.
  Tab - changer de plume : simple -> double -> gomme.
  Maj+flèches - se déplacer sans tracer.
  Caractères imprimables - légendes. Échap ou F4 - sortir.

## Fenêtres
  Ctrl+N - nouvelle, Ctrl+W - fermer, Alt+1...Alt+9 - fenêtre par numéro,
  Alt+0 - liste. Ctrl+\\ divise l'écran, F12 - passer à l'autre moitié.

## Rechercher et remplacer
  Casse, mots entiers, expressions régulières (\\1, \\g<nom> dans le
  remplacement). Remplacement avec confirmation ou tout d'un coup.

## Codages
  UTF-8, Windows-1251, KOI8-R, CP866 (DOS), UTF-16 etc. sont détectés
  automatiquement. Les fins de ligne (LF / CRLF) sont conservées.

## Réglages
  Affichage -> Langue : English, Русский, Français. Affichage -> Forme du curseur.
  Fichier de réglages : ~/.config/ded/config.json

## Quitter
  Alt+X ou Ctrl+Q. Les modifications non enregistrées ne sont jamais perdues sans question.
"""

_HELP = {"en": HELP_EN, "ru": HELP_RU, "fr": HELP_FR}


def help_text(lang):
    return _HELP.get(lang, HELP_EN)

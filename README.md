# Masked Love desktop tools

The Windows desktop app opens Masked Love in a dedicated Edge/Chrome profile and provides an incoming-chat view, message history, saved reply phrases, and a free-text reply draft. Sign in manually in the browser window, then press **Обновить**. The app displays chats whose newest message has `isMine == false`.

## What the desktop app does

- Reads the chat list and histories through the already-open browser page. The access token stays in that page's JavaScript context; the app never saves or exports the token.
- Displays the first chat-list response (up to 100 entries) and reports when the API says more pages exist. The next-page request shape was not present in the supplied schema, so this build does not fetch later pages.
- Opens the selected conversation on Masked Love and copies a selected saved phrase or typed reply to the clipboard. Check the recipient and send with the site's own send control.
- Leaves chat deletion to the site's own interface; a delete endpoint/request was not included in the supplied schema.
- Saves reply phrases as JSON under `%LOCALAPPDATA%\MaskedLoveSession\phrases.json`. Login state stays in `%LOCALAPPDATA%\MaskedLoveSession\BrowserProfile` and is managed by the browser.

Keep the browser profile private. Anyone with access to it may be able to use the signed-in account. Sign out on the site to end the session; close the browser before removing the profile folder.

## Download the Windows build

The `Build Windows app` GitHub Actions workflow uploads `MaskedLoveDesk.exe` and the small `masked-love-session.exe` launcher as the `masked-love-tools-windows-x64` artifact. Download it from the latest successful Actions run. Microsoft Edge or Google Chrome must already be installed.

## Build locally

Windows, Python 3.12 and Visual Studio C++ Build Tools:

```bat
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
pyinstaller --noconfirm --clean --onefile --windowed --name MaskedLoveDesk --collect-all playwright src\maskedlove_app.py
cmake -S . -B build -A x64
cmake --build build --config Release --parallel
```

The app uses Playwright to drive the installed browser; *Playwright does not bundle a browser in this build, so install Edge or Chrome separately.*
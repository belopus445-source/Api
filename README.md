# Masked Love session launcher

A small C++17 launcher that opens the site in a dedicated Chrome/Chromium/Edge profile. Sign in in the browser window; browser-managed cookies and site storage remain in that profile for later launches. The program does not export cookies or write session tokens as a portable file.

## Build

Linux (GCC or Clang):

```sh
g++ -std=c++17 -O2 -Wall -Wextra -Wpedantic -Wconversion -Wshadow src/main.cpp -o masked-love-session
./masked-love-session
```

Windows (Visual Studio Developer Command Prompt):

```bat
cl /std:c++17 /O2 /W4 /permissive- src\main.cpp /Fe:masked-love-session.exe
masked-love-session.exe
```

The default address is `https://masked.love/`. Pass the exact site URL as the first argument if its address differs:

```sh
./masked-love-session https://example.com/
```

The browser profile is stored at `%LOCALAPPDATA%\MaskedLoveSession\BrowserProfile` on Windows, or `$XDG_DATA_HOME/masked-love-session/browser-profile` (fallback: `~/.local/share/masked-love-session/browser-profile`) on Linux. Keep that folder private: anyone who can use the profile may be able to access the signed-in account. To sign out, sign out on the site in the launched browser; to fully remove the local session, close the browser and remove that profile folder.

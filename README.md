# C Drive Cleaner

A Windows 11 app that finds unneeded data on the C drive and cleans only what you tick.

**Get it:** download `C-Drive-Cleaner.exe` from [Releases](https://github.com/HRahman1777/os-drive-cleaner-health-check/releases).

**Build it yourself:** install Python 3.12, download this repository and run `powershell -ExecutionPolicy Bypass -File build.ps1`. It runs the tests and builds `dist\C Drive Cleaner.exe`.

**Run it:** open the `.exe`. For another PC, copy that one file. Nothing else needs installing.
If Windows shows "Windows protected your PC", choose **More info**, then **Run anyway**. The app is not signed.

| Page | What it does |
| --- | --- |
| Clean up | Temp files, browser and app caches, crash reports, Recycle Bin, Windows Update leftovers |
| App leftovers | Data folders that match no installed app. These are guesses, and they move to the Recycle Bin |
| PC health | Processor speed, free cores, memory, drive, battery, Windows status and an internet speed test, with plain advice |
| Memory | RAM per app, and closing apps |
| Startup apps | Turns startup apps on or off, like Task Manager |
| Large files | The biggest files and folders. Review only, it never deletes |
| History | Everything the app has done |

**Good to know**
- Everything on the Clean up page is deleted for good. Only App leftovers can be restored.
- Close your browsers before clearing their caches. The app skips a cache while its browser runs.
- Cookies, passwords, history and personal folders are never touched.
- The internet speed test runs only when you press its button. It contacts Cloudflare's public speed test and uses up to about 100 MB.
- The log is `%LOCALAPPDATA%\C Drive Cleaner\history.jsonl`.

- The steps that need administrator rights call Windows' own tools. The automated tests don't run those tools for real.

**New release:** change the number in `VERSION`, update `RELEASE_NOTES.md` and push to `main`. GitHub builds and publishes it.

## Developed by

- Hasibur Rahman ([HRahman1777](https://github.com/HRahman1777))
- Claude, by Anthropic

## License

[MIT](LICENSE). The app uses PySide6 (LGPL v3) and psutil (BSD 3-Clause), which keep their own licenses.

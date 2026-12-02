# QFLIForge
English | [简体中文](docs/README.zh-CN.md) | [繁體中文](docs/README.zh-TW.md)

QFLIForge is a C and C++ editor with offline lessons for learners and people who write small programs.

## Features

- Create C and C++ projects from templates.
- Edit source files with syntax highlighting.
- Keep several source files and headers in one project.
- Compile and run a project from the editor.
- Read program output and compiler errors.
- Stop a running program and run it again.
- Read C and C++ lessons and examples without an account.

## Platforms

- Android
- HarmonyOS (OHOS)
- Windows
- Linux
- macOS
- iOS

Windows, Linux, and macOS use a compiler on your computer.
On desktop, open Tools to choose Clang or GCC and its folder.
Windows also offers a compiler download from Tools.

## Getting started

1. Open QFLIForge.
2. Create a C or C++ project from a template.
3. Open the project file and edit the example program.
4. Select Run to compile and run the project.
5. Read the output, or open Lessons and Examples to continue learning.

For programs that read input, add the text to `input.txt` in the project folder before you select Run.
Use Stop to end a running program.

## Privacy

Projects and lessons work on your device without an account, and optional desktop compiler downloads use the internet.
HarmonyOS requests clipboard access when you paste text.

## Not supported

- No breakpoint debugger.
- No interactive keyboard input while a program runs from the editor.
- No terminal program commands on Android or iOS.

## Related projects

- [QFLIStudio](https://github.com/azurekiln2333/qflistudio-next): the main application.
- [QFLIStudio Core](https://github.com/azurekiln2333/qflistudio-core): shared editor and workspace components.
- [QFLIStudio language apps](https://github.com/azurekiln2333?tab=repositories): apps for other languages.

## License

QFLIForge uses the [GNU General Public License v3.0](LICENSE).
Third-party components keep their own licenses, as described in the [component license notes](docs/development.md#third-party-components).

Developer documentation: [docs/development.md](docs/development.md)

# QFLIForge
[English](../README.md) | 简体中文 | [繁體中文](README.zh-TW.md)

QFLIForge 是带离线课程的 C/C++ 编辑器，适合学习编程和编写小程序。

## 功能

- 从模板创建 C 和 C++ 项目。
- 使用语法高亮编辑代码。
- 在同一项目中管理源文件和头文件。
- 从编辑器编译并运行项目。
- 查看程序输出和编译错误。
- 停止程序后再次运行。
- 无需登录即可阅读 C 和 C++ 课程与示例。

## 支持平台

- Android
- HarmonyOS（OHOS）
- Windows
- Linux
- macOS
- iOS

Windows、Linux 和 macOS 使用电脑上的编译器。
在桌面版的工具页选择 Clang 或 GCC 及其目录。
Windows 版还支持从工具页下载编译器。

## 快速上手

1. 打开 QFLIForge。
2. 从模板创建 C 或 C++ 项目。
3. 打开项目文件，编辑示例程序。
4. 点击运行，编译并运行项目。
5. 查看输出，或阅读课程与示例继续练习。

程序需要输入时，请先把文本写入项目目录的 `input.txt`。
点击停止可结束正在运行的程序。

## 隐私与权限

无需登录即可在本机使用项目和课程，桌面版下载编译器时需要联网。
HarmonyOS 在粘贴文本时申请剪贴板权限。

## 不支持

- 不支持断点调试。
- 不支持在编辑器运行程序时实时键入输入。
- Android 和 iOS 不支持在终端运行程序命令。

## 相关项目

- [QFLIStudio](https://github.com/azurekiln2333/qflistudio-next)：主应用。
- [QFLIStudio Core](https://github.com/azurekiln2333/qflistudio-core)：共享编辑器和工作区组件。
- [QFLIStudio 语言应用](https://github.com/azurekiln2333?tab=repositories)：其他语言的应用。

## 许可证

QFLIForge 使用 [GNU GPL v3.0 许可证](../LICENSE)。
第三方组件保留各自的许可证，详见[组件许可证说明](development.md#third-party-components)。

开发者文档：[docs/development.md](development.md)

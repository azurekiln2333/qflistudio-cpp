# QFLIForge
[English](../README.md) | [简体中文](README.zh-CN.md) | 繁體中文

QFLIForge 是附有離線課程的 C/C++ 編輯器，適合學習程式設計和撰寫小型程式。

## 功能

- 從範本建立 C 和 C++ 專案。
- 使用語法醒目提示編輯程式碼。
- 在同一專案中管理原始檔和標頭檔。
- 從編輯器編譯並執行專案。
- 查看程式輸出和編譯錯誤。
- 停止程式後再次執行。
- 無須登入即可閱讀 C 和 C++ 課程與範例。

## 支援平台

- Android
- HarmonyOS（OHOS）
- Windows
- Linux
- macOS
- iOS

Windows、Linux 和 macOS 使用電腦上的編譯器。
在桌面版的工具頁選擇 Clang 或 GCC 及其資料夾。
Windows 版也支援從工具頁下載編譯器。

## 快速上手

1. 開啟 QFLIForge。
2. 從範本建立 C 或 C++ 專案。
3. 開啟專案檔案，編輯範例程式。
4. 點選執行，編譯並執行專案。
5. 查看輸出，或閱讀課程與範例繼續練習。

程式需要輸入時，請先將文字寫入專案資料夾的 `input.txt`。
點選停止可結束執行中的程式。

## 隱私與權限

無須登入即可在本機使用專案和課程，桌面版下載編譯器時需要連網。
HarmonyOS 在貼上文字時要求剪貼簿權限。

## 不支援

- 不支援中斷點除錯。
- 不支援在編輯器執行程式時即時鍵入輸入。
- Android 和 iOS 不支援在終端機執行程式命令。

## 相關專案

- [QFLIStudio](https://github.com/azurekiln2333/qflistudio-next)：主應用程式。
- [QFLIStudio Core](https://github.com/azurekiln2333/qflistudio-core)：共用編輯器和工作區元件。
- [QFLIStudio 語言應用程式](https://github.com/azurekiln2333?tab=repositories)：其他語言的應用程式。

## 授權條款

QFLIForge 使用 [GNU GPL v3.0 授權條款](../LICENSE)。
第三方元件保留各自的授權條款，詳見[元件授權說明](development.md#third-party-components)。

開發者文件：[docs/development.md](development.md)

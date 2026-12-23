# M5Stack Tab5 網頁模擬器

在瀏覽器編輯 Arduino C++ 或 MicroPython 程式，透過本機服務預覽畫面、模擬單點觸控、六軸 IMU 和數位 GPIO。模擬器只實作部分 Tab5 API，未完整模擬 ESP32-P4。Windows 和 Linux 尚未在原生系統完成測試。

> **只執行可信任的程式。** 程式會以目前帳號的權限執行，可以存取本機檔案與網路。請勿將服務公開到網際網路。

[查看功能關聯圖](doc/FEATURE_MAP.md) · 執行與預覽、虛擬硬體、檔案與草稿、安裝與測試

[選用 MCP](doc/MCP.md) · 查詢 Arduino C++ 與 MicroPython API、腳位圖、執行狀態、GPIO、觸控和 IMU。預設唯讀。另可啟用 [AI 沙箱](doc/MCP.md#ai-沙箱)，讓 AI 在獨立容器內編輯、編譯、執行測試程式及操作虛擬硬體。一般使用可略過 MCP 和 Docker。

## 快速開始

安裝 [Git](https://git-scm.com/downloads) 後，在可寫入的目錄開啟終端機，從 GitHub 複製儲存庫。

```sh
git clone https://github.com/Darktt/M5stack-Tab5-emulator.git
cd M5stack-Tab5-emulator
```

首次安裝需要網路，請以一般使用者執行安裝器，依照系統提示確認授權。

| 作業系統 | 首次安裝 | 日常啟動 |
| --- | --- | --- |
| macOS | 雙擊 `Install.command` | 雙擊 `Start.command` |
| Windows 10 / 11 x64 | 雙擊 `Install.bat` | 雙擊 `Start.bat` |
| Linux 桌面 | `sh Install.sh` | `sh Start.sh` |

如需 MCP，另執行 [Install-MCP.command](Install-MCP.command)（macOS）、[Install-MCP.bat](Install-MCP.bat)（Windows）或 `sh Install-MCP.sh`（Linux）。[安裝與連線說明](doc/MCP.md#安裝選用套件) 包含範例和移除方式。

看到 `Tab5 dependency checks passed.` 表示環境檢查通過。啟動後若瀏覽器沒有自動開啟，請複製終端機顯示的完整網址，包含連接埠。使用期間保持終端機開啟，結束時按 **Ctrl+C**。

## 無頭命令列

CLI 使用本機 Linux Docker 引擎執行程式，支援 UTF-8 的 Arduino C++（`.ino`、`.cpp`）及 MicroPython（`.py`）。只需安裝 Pillow，無須安裝 MCP SDK、啟動瀏覽器或開啟 MCP 連線。執行環境沿用 [AI 沙箱的 Docker 條件](doc/MCP.md#ai-沙箱)。

在專案根目錄執行以下 macOS／Linux 指令。Windows 請用 `py -3` 建立環境，並以 `.venv/Scripts/python.exe` 執行後續指令。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install 'Pillow>=10.1'
.venv/bin/python -B -m emulator.sandbox.docker

.venv/bin/python -B -m adapters.cli examples/TouchDisplayTest/TouchDisplayTest.ino \
  --tap 640 360 --before-png cpp-before.png --png cpp-after.png

.venv/bin/python -B -m adapters.cli examples/TouchDisplayTest/main.py \
  --tap 640 360 --before-png py-before.png --png py-after.png
```

- 只指定 `--png` 時，CLI 等待第一張可擷取的影格。指定 `--tap X Y` 時，CLI 等待初始影格、點按後等待新的 `display.updated`，再輸出更新後的 PNG。`--before-png` 可另存點按前的影格。
- `--tap-ms` 預設 150 毫秒，可設 20–2000。`--wait-ms` 預設每張影格 5000 毫秒，可設 1–10000。完成擷取後會結束工作階段及容器。
- 成功時標準輸出為一筆 JSON，包含每張 PNG 的路徑、執行編號、影格編號、尺寸和方向。輸出目錄須已存在，同名 PNG 會被取代。執行失敗或等不到新影格時，以非零狀態退出並在標準錯誤輸出原因。

目前每次 CLI 執行可點按一次。持續繪圖的程式可能在點按後自行更新，CLI 等待的是點按游標之後的畫面事件。要驗證按鈕反應，可依 [雙語觸控範例](examples/TouchDisplayTest/) 比對預期區域。

## 應用程式自訂設定網頁

選擇語言，按「載入網頁範例」→「執行」→「開啟應用網頁」。在程式碼中自行編寫 HTML、路由和保存方式。範例用明文儲存，請只使用測試金鑰。詳見 [應用程式網頁與移植說明](doc/APP_WEB.md)。

## 各平台安裝注意事項

### macOS

若缺少 Apple Command Line Tools，請在系統視窗確認安裝並等候完成。安裝器會用 [Homebrew](https://docs.brew.sh/Installation) 補齊 Python 或 MicroPython，必要時先啟動 Homebrew 官方安裝程序。

### Windows

- 需要 [WinGet](https://learn.microsoft.com/windows/package-manager/winget/)，可透過 Microsoft Store 的「應用程式安裝程式」取得。
- 缺少 Python 或 Tk 時，安裝器會嘗試安裝 Python 3.13。若現有 Python 缺少 Tk，請在 Python 安裝程式選擇 **Modify**，加入 Tcl/Tk。
- 缺少編譯器時使用 [MSYS2](https://www.msys2.org/) 的 UCRT64 GCC，預設位置為 `C:\msys64`。若安裝在其他位置，請將對應的 `ucrt64\bin` 加入 `PATH`。套件庫過舊時請先在 MSYS2 內完成更新。
- [Windows 版 MicroPython](https://github.com/micropython/micropython/tree/master/ports/windows) 仍屬實驗性，安裝器預設採用 CPython 相容模式。已有 MicroPython 時可將它加入 `PATH`。

### Linux

支援使用 apt、dnf 或 pacman 的桌面環境。請在模擬器資料夾內開啟終端機。安裝需要 sudo 或套件管理權限，系統套件庫須提供 Python 3.10 以上版本。Arch 使用者請先確認套件庫已同步。

安裝器會補齊 Python、Tk 和 C++ 編譯器。若套件庫提供 `micropython`，也會一併安裝。

## 執行環境與檢查

- **C++** 需要支援 C++17 的 `g++` 或 `clang++`。可用環境變數 `CXX` 指定編譯器完整路徑。Windows 建議使用 MinGW-w64 g++，目前不支援 `cl.exe`。
- **MicroPython** 預設從 `PATH` 尋找 `micropython`，也可用 `MICROPYTHON` 指定執行檔。若選單顯示 **Python (CPython)**，代表使用 Python 3 搭配部分時間函式和模擬硬體 API，語法、函式庫與時序可能和實機不同。
- **選檔視窗** 優先使用瀏覽器的直接檔案存取功能。Windows 和 Linux 的系統選檔視窗需要桌面環境與 tkinter，可執行 `python -m tkinter` 或 `python3 -m tkinter` 檢查。

若要重新檢查環境，請執行 `python3 source/check_setup.py`，Windows 可用 `py -3 source/check_setup.py`。檢查會編譯並執行簡短的 C++ 程式、測試模擬器模組及確認選檔元件是否存在，不會安裝套件。

## 暫存工作階段

手動測試同一個應用程式的不同設定時，在專案目錄執行 `python3 -B source/server.py --temporary`，Windows 使用 `py -3 -B source/server.py --temporary`。每次啟動都有獨立草稿和應用資料，可在同一服務內重跑程式確認資料保存。暫存模式不提供選檔與寫回原檔，正常關閉服務時會清除資料。請用 Ctrl+C 關閉服務，單獨關閉網頁仍會保留工作階段。

加入 `--mcp-readonly` 可開放唯讀查詢。在網頁的「MCP 連線管理」查看連線、關閉事件查詢或撤銷權限。詳細操作和資源上限見 [MCP 說明](doc/MCP.md#資料與權限)。

**暫存目錄只用於分開資料。** 手動執行的程式仍能使用目前帳號的檔案和網路權限，請只執行可信任的程式。

## 跨分頁同步

將**同一個本機網址**開在兩個分頁，即可同步已自動儲存的草稿、GPIO、觸控和 IMU。此功能隨本機服務啟用，無須安裝 MCP。若連線暫時中斷，網頁會自動重試。請保留有未儲存修改的分頁，直到確認儲存成功。

若兩邊同時修改草稿，較晚送出的分頁會暫停自動儲存。按「比較版本」查看差異，可選擇繼續編輯、載入其他分頁版本，或以本頁版本更新草稿。版本選擇涵蓋兩種語言，請先另存需要保留的程式。檔案寫入權限不跨分頁共用。

## 草稿與版本控制

每種語言各保留一份草稿。重新整理後可恢復草稿，若要繼續寫回原檔，請重新開啟該檔案。

`.tab5-drafts.json` 包含私人程式碼，已列入 `.gitignore`。若它已被 Git 追蹤，新增忽略規則不會自動移除既有紀錄。

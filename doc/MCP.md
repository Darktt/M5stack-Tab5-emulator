# Tab5 MCP 與事件同步

[回到 README](../README.md) · [架構與 Roadmap](ARCHITECTURE.md)

平常照原本方式開啟 `Start` 即可。一般啟動器不載入 MCP SDK，也不開啟唯讀連線。若要讓 AI 查詢正在執行的程式，請選 **Attach**。

## 安裝選用套件

一般使用者只需安裝模擬器。要使用 MCP 時，先確認有含 `venv` 和 `ensurepip` 的 Python 3.10 以上版本，再從專案目錄執行對應安裝器。

| 作業系統 | 選用安裝器 | MCP 用戶端的執行檔 |
| --- | --- | --- |
| macOS | 雙擊 [Install-MCP.command](../Install-MCP.command) | `.venv-mcp/bin/python` |
| Windows | 雙擊 [Install-MCP.bat](../Install-MCP.bat) | `.venv-mcp\Scripts\python.exe` |
| Linux | [Install-MCP.sh](../Install-MCP.sh)，執行 `sh Install-MCP.sh` | `.venv-mcp/bin/python` |

首次安裝需連網。安裝器會建立或重用 `.venv-mcp`，依 [requirements.txt](../adapters/mcp_server/requirements.txt) 安裝 SDK 及 AI 截圖用的 Pillow，檢查相依套件，並啟動空白裝置測試 stdio、文件與腳位圖。完成後會顯示 `MCP ready` 和含絕對路徑的 Launch 設定。將 `tab5` 項目合併到用戶端既有設定即可。安裝器不會自動連入個人編輯器或改寫用戶端設定。

- **更新**　停止舊的 MCP 程序後重新執行同一個安裝器。若用戶端原先指向專案根目錄的 `tab5_mcp.py`，請將執行參數更新為 `source/tab5_mcp.py` 的絕對路徑。
- **移除**　先在用戶端移除 Tab5 連線，再移除專案內的 `.venv-mcp`。原本的 Start 啟動器仍可使用。
- **Linux 缺少 venv**　Debian 或 Ubuntu 可執行 `sudo apt install python3-venv` 後重試。請用一般帳號執行 MCP 安裝器。
- **無法啟動虛擬環境**　若搬移專案或更新 Python 後，舊環境指向不存在的執行檔，請先將 `.venv-mcp` 移至專案外備份，再重新安裝。

## Attach 到瀏覽器使用的模擬器

1. 在專案目錄執行 `python3 -B source/server.py --mcp-readonly`，Windows 用 `py -3 -B source/server.py --mcp-readonly`。使用這次新開的網頁。若 Windows 找不到編譯器，請先把安裝器使用的 `C:\msys64\ucrt64\bin` 加入這個終端機的 PATH。
2. 在支援 stdio 的 MCP 用戶端新增伺服器。下方是採用 `mcpServers` 格式的範例。把三處 `/path/to/Tab5` 換成專案的絕對路徑。Windows 可使用正斜線，並將執行檔改為 `.venv-mcp/Scripts/python.exe`。
3. 連線後，在網頁執行可信任的程式。可請 AI「用 tab5_get_status 讀取目前觸控位置、加速度和 G54 電位」。瀏覽器連線後，待機時也能查詢面板輸入。停止程式會釋放觸控並清除輸出。尚未初始化的空白裝置會回傳空的 GPIO 和 `null` 感測資料。
4. 離開 MCP 用戶端會保留網頁和程式。要關閉唯讀介面，在執行服務的終端機按 Ctrl+C。重新啟動服務後須讓用戶端重新連線。

```json
{
  "mcpServers": {
    "tab5": {
      "command": "/path/to/Tab5/.venv-mcp/bin/python",
      "args": [
        "-B",
        "/path/to/Tab5/source/tab5_mcp.py",
        "--attach",
        "/path/to/Tab5/.tab5-mcp.json"
      ]
    }
  }
}
```

**Launch** 可用來測試連線和查詢環境。移除最後兩個參數 `--attach` 和檔案路徑，即可啟動獨立的空白裝置。這個模式不開啟網頁，沒有執行中的程式，也不會自動搜尋本機的編輯器。

## AI 沙箱

若只要查詢文件或觀察瀏覽器，保留原本設定即可。要讓 AI 自行測試，請另建一條 `tab5-ai` 連線。啟用後，用戶端可以在該工作階段內自行替換和執行測試程式。只授權可信任的用戶端，請勿貼入真實金鑰。

1. 完成上方 MCP 安裝。另備可使用本機 Docker CLI 的 Linux 容器引擎，需支援 cgroup v2、CPU、記憶體、程序限制與 seccomp。macOS 和 Windows 可使用 Docker Desktop 的 Linux 引擎。只接受本機 Unix socket 或 Windows named pipe。
2. 在專案根目錄執行以下指令。首次建置需連網取得 Alpine、g++、Python 和 MicroPython。更新模擬標頭、Python 模組、Dockerfile 或容器工作程式後重新建置。

```sh
# macOS / Linux
.venv-mcp/bin/python -B -m emulator.sandbox.docker
```

```powershell
# Windows
.\.venv-mcp\Scripts\python.exe -B -m emulator.sandbox.docker
```

3. 確認顯示 `Tab5 sandbox image ready`。將下列路徑換成專案絕對路徑，Windows 使用上表的 Python 執行檔。用戶端的 PATH 也要能找到 `docker`。

```json
{
  "mcpServers": {
    "tab5-ai": {
      "command": "/path/to/Tab5/.venv-mcp/bin/python",
      "args": ["-B", "/path/to/Tab5/source/tab5_mcp.py", "--ai"]
    }
  }
}
```

4. 用 `tab5_get_capabilities` 確認 `sandbox`、`execute` 和 `screenshot` 都為 `true`。`--ai` 不能搭配 `--attach`。缺少引擎、映像版本不符或啟動檢查失敗時，AI 服務會直接退出。每次編譯和執行也會重新檢查隔離，失敗時不傳入原始碼，不會改用主機執行。
5. 關閉這條 stdio 連線即可結束工作階段。移除 `--ai` 可恢復唯讀 Launch。若要刪除本機映像，在停止所有測試後執行 `docker image rm tab5-sandbox:1`。

### 用 AI 驗證程式

每條 AI 連線從空白程式開始，一次只能執行一項工作。以下 15 個工具只在此模式提供，另可用下方 7 個共用查詢工具與 11 個資源。

| 工具 | 用法 |
| --- | --- |
| `tab5_get_code`、`tab5_set_code` | 讀取測試副本，傳入 `language`（`cpp` 或 `py`）、完整 `code` 與 `base_revision`。首次版本是 0，衝突時重讀後再修改 |
| `tab5_compile`、`tab5_run` | 皆傳入 `code_revision`。前者只編譯或檢查 MicroPython 語法，後者在新容器重編後啟動，回傳 `run_id` |
| `tab5_capture_screen` | 傳入 `run_id`，取得該次執行的最新 PNG 及影格資訊 |
| `tab5_get_errors`、`tab5_stop` | 取回階段、原因與可解析的行列。停止需指定目前的 `run_id`。結束後查 `tab5_get_status.last_result` 取得最後輸出電位 |
| `tab5_configure_gpio`、`tab5_set_gpio` | `pin` 為 0–54，`mode` 為 `input`、`output` 或 `remove`。只有輸入能指定 `value` 0 或 1，輸出由程式產生 |
| `tab5_wait_for_gpio` | 傳入 `run_id`、`pin`、`value`、`after` 與選填 `timeout_ms`（預設 2000，最多 10000）。只比對游標之後的輸出變化。現值請查 `tab5_list_gpio` |
| `tab5_set_acceleration`、`tab5_set_gyroscope` | 各傳入 `x`、`y`、`z`，分別限制在 ±2 g 和 ±360 °/s |
| `tab5_press`、`tab5_release`、`tab5_tap` | 按下或移動、放開、點一下。`x` 為 0–1279，`y` 為 0–719，點按 `duration_ms` 為 20–2000 |

可直接請 AI「用 MicroPython 寫一個持續將 G53 輸入複製到 G54 輸出的程式。將 G53 設為輸入、G54 設為輸出，編譯並執行。先確認 G54 為 LOW，再將 G53 設為 HIGH，使用設定時回傳的 cursor 當作 after 等待 G54 變為 HIGH。回報結果並停止程式。」兩種語言的完整範例見 [整合測試](../adapters/mcp_server/tests/test_ai.py)。

### 擷取 AI 測試畫面

1. 呼叫 `tab5_run` 並記下 `run_id`。用 `tab5_get_display_info` 查詢該次執行的 `frame_id`，或以執行前的事件游標透過 `tab5_get_events` 查詢對應的 `display.updated`。首批繪圖完成前，`frame_id` 是 `null`。
2. 呼叫 `tab5_capture_screen` 並傳入該 `run_id`。回應包含 MCP `image/png` 影像及 `run_id`、`frame_id`、`width`、`height`、`orientation`。影格為 1280 × 720 RGB888，固定橫向，編號從每次執行的 1 開始。
3. 結束後仍可擷取該次最後一張已發布的影格。接受下一次執行或編譯、替換測試程式，或中斷連線時會捨棄影格。指定舊的執行編號或尚未繪圖的執行會回傳工具錯誤。

影格在 MCP 程序內以繪圖指令重建，只在記憶體保存。每批指令只發一筆 `display.updated`，執行中通常相隔至少 100 毫秒，正常結束或容器回報執行錯誤時會發布最後一批。字形和圓形邊緣可能與 Canvas 不同。可用 [雙語固定測試圖](../examples/DisplayTestPattern/) 驗證，或執行 [觸控與畫面更新測試](../examples/TouchDisplayTest/)。

### 隔離與限制

- 工作階段只在記憶體保留程式、硬體狀態和最新影格。每次編譯或執行建立一次性容器，不掛載專案、家目錄或 Docker socket。沒有對外網路，只有容器內的 loopback。無法連到個人編輯器、保存應用資料或使用應用設定網站。[設定網頁整合測試](APP_WEB.md#docker-沙箱設定網頁測試)只在測試容器內執行，未新增 MCP 工具。
- 使用非 root 身分，移除 Linux capabilities，禁止提升權限，檢查 seccomp、唯讀根檔案系統和資源上限。每個容器最多 1 CPU、512 MiB 記憶體、32 個程序或執行緒，`/work` 使用 64 MiB tmpfs，單檔上限 16 MiB。
- 原始碼最多 100,000 UTF-8 位元組。編譯限 30 秒與 64 KiB 輸出，執行限 120 秒與 4 MiB 輸出，各階段最多 100,000 行。繪圖指令每筆最多 512 位元組。容器以單調時鐘的整秒區間計算，每個區間最多 200 筆，每次執行最多 12,000 筆及 512 KiB。超長繪圖行會略過，超過頻率或總量會停止執行並回報 `output_limit`。程式輸出可模擬 GPIO 與繪圖指令。
- 容器共用 Linux 核心。信任邊界包含本機 Docker 引擎、映像、核心與這份專案。建置標籤用於比對版本，無法驗證惡意替換的引擎或映像。請保持環境更新，不要將此服務開放給不受信任的遠端使用者。可參閱 [Docker 執行選項](https://docs.docker.com/engine/containers/run/)、[資源限制](https://docs.docker.com/engine/containers/resource_constraints/)及 [seccomp](https://docs.docker.com/engine/security/seccomp/)。

## 可查詢的資料

| 工具 | 資源 | 內容 |
| --- | --- | --- |
| `tab5_list_devices` | `tab5://device/info` | 本次連線唯一授權的虛擬裝置 |
| `tab5_get_capabilities` | `tab5://device/capabilities` | C++ 編譯器、Python 執行環境及目前權限 |
| `tab5_get_status` | `tab5://runtime/status`、`tab5://hardware/touch`、`tab5://hardware/imu` | 工具一次取得執行狀態、觸控、IMU 和 GPIO。加速度單位為 g，角速度為 °/s |
| `tab5_get_events` | 依工作階段與序號查詢 | 讀取新事件、最新快照與下一次查詢的游標 |
| `tab5_get_pin_map` | `tab5://hardware/pinmap` | GPIO 用途、占用狀態、注意事項與接頭位置 |
| `tab5_list_gpio` | `tab5://hardware/gpio` | 瀏覽器設定的輸入與程式最近輸出的電位。未出現的腳位不能推定為 LOW |
| `tab5_get_display_info` | `tab5://display/info` | 虛擬螢幕解析度與方向 |

### 查詢文件與腳位

目前提供 7 個唯讀工具及 11 個資源。以下文件以 Markdown 回傳。每次讀取都會驗證目前連線，包括查閱靜態文件和腳位圖。

| 資源 | 內容 |
| --- | --- |
| `tab5://docs/arduino` | [Arduino C++ API 與範例](mcp/arduino.md) |
| `tab5://docs/micropython` | [MicroPython API 與範例](mcp/micropython.md) |
| `tab5://docs/limitations` | [相容模式與移植限制](mcp/limitations.md) |

可請 AI「使用 `tab5_get_pin_map` 查詢 G31，說明它跟哪些內建裝置共用」或「讀取 `tab5://docs/micropython`，用模擬器支援的 API 寫一段觸控程式」。

| `tab5_get_pin_map` 參數 | 查詢範圍 |
| --- | --- |
| `{}` | 全部 G0–G54 與 5 個接頭的配置，與 `tab5://hardware/pinmap` 相同 |
| `{"pin":31}` | G31 的用途、占用狀態、注意事項，以及包含它的接頭 |
| `{"connector":"PORT.A"}` | 指定接頭的完整排列。可用 M5-Bus、PORT.A、ExtPort1、ExtPort2、COM.X |
| `{"connector":"M5-Bus","pin":31}` | 確認該腳位在指定接頭上，組合不符時回傳錯誤 |

`pinmap.connectors` 各自附有方向說明與欄數。`cells` 依列排列，數字代表 GPIO 編號，字串為電源、接地或其他訊號，`null` 為空位。`pinmap.pins` 列出腳位用途與占用分類。此表沿用模擬器的 C145 V1.0 配置，請比對 [M5Stack 官方 PinMap](https://docs.m5stack.com/en/core/Tab5) 和手邊的硬體版本。要確認目前虛擬輸入與輸出電位，請另查 `tab5_list_gpio`。

## 事件同步與重連

**用 MCP 追蹤變化**

1. 呼叫 `tab5_get_status`，記下回傳的 `session_id` 和 `cursor`。
2. 將這兩個值分別傳入 `tab5_get_events` 的 `session_id` 和 `after`。回傳的 `events` 依序號排列，只包含指定序號之後的變化。沒有新事件時，陣列為空。
3. 處理完這批資料才保存新的 `cursor`。如果 stdio 用戶端重啟，重新 Attach 到同一服務後可接續查詢。MCP 使用主動查詢，不會自行推送通知。
4. 核心只在記憶體保留最近 128 筆事件。若游標過期或超前，`reset` 為 `true`，請以回傳的 `snapshot` 和 `cursor` 重新建立狀態，期間的短暫動作無法還原。模擬器重啟會產生新的工作階段，舊 ID 會被拒絕。

每筆事件帶有 `session_id`、`device_id`、`seq`、Unix 時間 `time`、`source`、`type`、版本與相關的 `run_id`。可觀察草稿變更、GPIO、IMU、觸控、執行開始與結束、編譯或執行錯誤、應用網站啟停。編輯事件僅通知版本，錯誤事件僅提供類別與原因。應用網站事件不含網址。

**用兩個分頁操作**

將同一個本機網址開在兩個分頁。瀏覽器透過帶有編輯器憑證的 `POST /events` 接收 SSE，每 5 秒可收到事件或心跳。中斷時以 0.5 至 8 秒的間隔重試，透過 `Last-Event-ID` 續接。畫面依照快照更新，只有編輯器可以透過 `POST /draft/read` 另取草稿。此機制不會重播 Canvas 繪圖或程式日誌。

| 版本 | 用途 | 過期時的處理 |
| --- | --- | --- |
| `code_revision` | 兩種語言、檔名和選取語言共用一份草稿。儲存時帶入 `base` | HTTP 409，暫停自動儲存並開放比較。選用本頁版本時會再次核對比較時的版本 |
| `input_revision` | 面板送出 `X-Input-Revision`，涵蓋 GPIO 配置、電位、IMU 與觸控 | HTTP 409，套用最新面板並提示重試 |
| `state_revision` | 追蹤執行狀態與硬體變化 | 程式輸出不會造成輸入或草稿的寫入衝突 |

事件、面板與版本只在目前服務存活期間有效。個人模式的草稿可跨重啟保留。從檔案開啟 HTML、使用不同服務埠或另開一份服務都不會共用事件串流。

## 資料與權限

### 選擇資料保存方式

| 模式 | 啟動方式 | 草稿與應用設定 |
| --- | --- | --- |
| 個人 | 原本的 Start 或 `python3 -B source/server.py` | 保留專案內的草稿和應用資料，允許使用者開啟及儲存檔案 |
| 暫存手動測試 | `python3 -B source/server.py --temporary` | 每次啟動建立私有暫存目錄。同一服務重跑可沿用，跨服務不共用。停用開啟檔案、儲存和另存新檔 |
| 自動化 Launch | MCP 用戶端啟動 `source/tab5_mcp.py`，不帶參數 | 獨立空白裝置，核心拒絕編譯、執行與硬體輸入。沒有編輯器和個人資料路由 |
| AI 沙箱 | `source/tab5_mcp.py --ai` | 僅保存本次連線的記憶體測試副本，每次編譯或執行使用新容器 |

兩種網頁模式都可加上 `--mcp-readonly`。Windows 請將 `python3` 換成 `py -3`。個人模式使用 `.tab5-mcp.json`。暫存模式使用 `.tab5-mcp-<工作階段 ID>.json`，可同時啟動多份。請以終端機顯示的檔名設定 `--attach`。

正常關閉服務會清除連線檔、停止所屬程式並移除暫存資料。關閉網頁分頁不會終止服務。若被強制結束，檔案可能殘留。確認原服務已結束後才移除失效連線檔。請勿公開或提交連線檔。

### 管理已授權的用戶端

1. 在啟用唯讀連線的模擬器網頁展開「MCP 連線管理」。以 `tab5_get_capabilities` 回傳的 `client_id` 核對用戶端，查看剩餘時間。
2. 按「關閉事件查詢」可單獨禁止該用戶端讀取事件紀錄。該用戶端仍可查詢目前的狀態。按「允許事件查詢」可恢復存取，包含尚未淘汰的事件。
3. 按「撤銷」立即拒絕該連線後續請求，其他連線不受影響。按「撤銷全部並暫停」會中止所有授權。兩種操作都會停用現有的連線檔，避免被撤銷的用戶端立即重新連線。
4. 確認可讀取連線檔的程式都可信任，再按「更新憑證並開放連線」。新連線須重新讀取該檔案，舊的副本失效。若某個程式仍有權讀取更新後的檔案，它仍可申請新的唯讀連線。

本機控制介面使用第 2 版連線檔，請一起更新伺服器和 MCP 轉接器並重新啟動。控制介面只接受本機連線，與網頁編輯器使用不同的連接埠與憑證。連線檔只供建立連線，每條連線另有獨立憑證。正常離線會釋放授權，異常中斷可手動撤銷或等待到期。權限操作最近 32 筆記錄只保留在記憶體內，包含時間、動作及用戶端 ID。

### 網頁與唯讀連線的資源限制

| 項目 | 目前的上限 |
| --- | --- |
| MCP 授權 | 同時 4 條，每條 60 分鐘，每條每秒最多 30 次狀態或事件查詢。超額回傳 HTTP 429 |
| HTTP 同時處理數 | 編輯器 24、唯讀控制端 8、Arduino 應用網頁 8。超額連線會關閉 |
| 程式碼與編譯 | 100,000 位元組，編譯 30 秒，編譯器輸出 64 KiB，最多顯示前 8,000 位元組 |
| 執行 | 每個工作階段同時一個程式，最長 120 秒，輸出最多 4 MiB 或 100,000 筆，每筆最多讀取 4,096 位元組 |
| Arduino 網頁 | 每份回應檔最多 1 MiB，含狀態及格式欄位 |
| 暫存模式的 macOS、Linux 子程序 | 另設 CPU 時間上限及單檔 16 MiB 上限，停用 core dump。Linux 另限制虛擬位址空間，編譯 1 GiB、執行 512 MiB |

超過時間或輸出限制會停止程式，可透過事件的 `reason` 辨認 `timeout`、`compile_timeout`、`output_limit` 和 `compiler_output_limit`。Windows 使用共用的時間、輸出和連線上限，沒有上述 POSIX 限制。

**安全邊界**　暫存模式只傳遞必要的系統環境變數並將家目錄及暫存路徑指向工作階段。這些機制無法阻止手動執行的程式存取其他本機檔案或連網，也不限制整個目錄的總容量。唯讀 Launch 和 Attach 都不提供程式碼、草稿、應用設定、日誌、截圖、寫入檔案或執行程式的工具，能力查詢中的 `execute` 和 `screenshot` 均為 `false`。

## 開發檢查點

沙箱整合測試需先完成上面的建置，並在執行第二條測試指令前設定環境變數 `TAB5_TEST_SANDBOX=1`。未設定時會略過實際容器測試。

在專案目錄執行以下測試。Windows 將 Python 路徑換成上方 PowerShell 版本。

```sh
python3 -B -m unittest discover -s tests -v
.venv-mcp/bin/python -B -m unittest discover -s adapters/mcp_server/tests -v
```

| Roadmap | 本次範圍 | 待完成 |
| --- | --- | --- |
| 0–1 | 確認基準，抽出執行管理、應用網站生命週期和選檔存檔。測試可直接呼叫核心 | 原生選檔視窗需手動驗證 |
| 2 | 硬體與草稿同步、事件續接、快照復原及版本衝突處理 | 結構化錯誤定位與顯示畫面事件 |
| 3 | 獨立資料目錄、逐一授權與撤銷、執行限制、斷線清理及禁止自動執行 | 一般模式限手動執行可信任的程式 |
| 4 | stdio、Launch、Attach、7 個工具、11 個資源、3 個選用安裝器 | Windows 與 Linux 原生環境驗證 |
| 5 | Linux 容器隔離、14 個測試工具、兩種語言、結構化錯誤與虛擬硬體 | 觸控前後的畫面驗證 |
| 6 | 無頭影格、雙語觸控畫面驗證、AI 沙箱截圖與 [獨立 CLI](../README.md#無頭命令列) | — |

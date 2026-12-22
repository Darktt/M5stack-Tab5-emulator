# Tab5 唯讀 MCP 與事件同步

[回到 README](README.md) · [架構與 Roadmap](ARCHITECTURE.md)

平常照原本方式開啟 `Start` 即可。一般啟動器不載入 MCP SDK，也不開啟唯讀連線。若要讓 AI 查詢正在執行的程式，請選 **Attach**。

## 安裝選用套件

在專案目錄下執行。使用獨立的 Python 虛擬環境，移除 `.venv-mcp` 不會影響模擬器。已在 macOS 使用 Python 3.14 測試。

**macOS 和 Linux**

```sh
python3 -m venv .venv-mcp
.venv-mcp/bin/python -m pip install -r adapters/mcp_server/requirements.txt
```

**Windows PowerShell**

```powershell
py -3 -m venv .venv-mcp
.\.venv-mcp\Scripts\python.exe -m pip install -r adapters\mcp_server\requirements.txt
```

## Attach 到瀏覽器使用的模擬器

1. 在專案目錄執行 `python3 -B server.py --mcp-readonly`，Windows 用 `py -3 -B server.py --mcp-readonly`。使用這次新開的網頁。若 Windows 找不到編譯器，請先把安裝器使用的 `C:\msys64\ucrt64\bin` 加入這個終端機的 PATH。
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
        "/path/to/Tab5/tab5_mcp.py",
        "--attach",
        "/path/to/Tab5/.tab5-mcp.json"
      ]
    }
  }
}
```

**Launch** 可用來測試連線和查詢環境。移除最後兩個參數 `--attach` 和檔案路徑，即可啟動獨立的空白裝置。這個模式不開啟網頁，沒有執行中的程式，也不會自動搜尋本機的編輯器。

## 可查詢的資料

| 工具 | 資源 | 內容 |
| --- | --- | --- |
| `tab5_list_devices` | `tab5://device/info` | 本次連線唯一授權的虛擬裝置 |
| `tab5_get_capabilities` | `tab5://device/capabilities` | C++ 編譯器、Python 執行環境及唯讀限制 |
| `tab5_get_status` | `tab5://runtime/status`、`tab5://hardware/touch`、`tab5://hardware/imu` | 工具一次取得執行狀態、觸控、IMU 和 GPIO。加速度單位為 g，角速度為 °/s |
| `tab5_get_events` | 依工作階段與序號查詢 | 讀取新事件、最新快照與下一次查詢的游標 |
| `tab5_list_gpio` | `tab5://hardware/gpio` | 瀏覽器設定的輸入與程式最近輸出的電位。未出現的腳位不能推定為 LOW |
| `tab5_get_display_info` | `tab5://display/info` | 虛擬螢幕解析度與方向 |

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
| 個人 | 原本的 Start 或 `python3 -B server.py` | 保留專案內的草稿和應用資料，允許使用者開啟及儲存檔案 |
| 暫存手動測試 | `python3 -B server.py --temporary` | 每次啟動建立私有暫存目錄。同一服務重跑可沿用，跨服務不共用。停用開啟檔案、儲存和另存新檔 |
| 自動化 Launch | MCP 用戶端啟動 `tab5_mcp.py`，不帶 Attach | 獨立空白裝置，核心拒絕編譯、執行與硬體輸入。沒有編輯器和個人資料路由 |

兩種網頁模式都可加上 `--mcp-readonly`。Windows 請將 `python3` 換成 `py -3`。個人模式使用 `.tab5-mcp.json`。暫存模式使用 `.tab5-mcp-<工作階段 ID>.json`，可同時啟動多份。請以終端機顯示的檔名設定 `--attach`。

正常關閉服務會清除連線檔、停止所屬程式並移除暫存資料。關閉網頁分頁不會終止服務。若被強制結束，檔案可能殘留。確認原服務已結束後才移除失效連線檔。請勿公開或提交連線檔。

### 管理已授權的用戶端

1. 在啟用唯讀連線的模擬器網頁展開「MCP 連線管理」。以 `tab5_get_capabilities` 回傳的 `client_id` 核對用戶端，查看剩餘時間。
2. 按「關閉事件查詢」可單獨禁止該用戶端讀取事件紀錄。該用戶端仍可查詢目前的狀態。按「允許事件查詢」可恢復存取，包含尚未淘汰的事件。
3. 按「撤銷」立即拒絕該連線後續請求，其他連線不受影響。按「撤銷全部並暫停」會中止所有授權。兩種操作都會停用現有的連線檔，避免被撤銷的用戶端立即重新連線。
4. 確認可讀取連線檔的程式都可信任，再按「更新憑證並開放連線」。新連線須重新讀取該檔案，舊的副本失效。若某個程式仍有權讀取更新後的檔案，它仍可申請新的唯讀連線。

本機控制介面使用第 2 版連線檔，請一起更新伺服器和 MCP 轉接器並重新啟動。控制介面只接受本機連線，與網頁編輯器使用不同的連接埠與憑證。連線檔只供建立連線，每條連線另有獨立憑證。正常離線會釋放授權，異常中斷可手動撤銷或等待到期。權限操作最近 32 筆記錄只保留在記憶體內，包含時間、動作及用戶端 ID。

### 資源限制

| 項目 | 目前的上限 |
| --- | --- |
| MCP 授權 | 同時 4 條，每條 60 分鐘，每條每秒最多 30 次狀態或事件查詢。超額回傳 HTTP 429 |
| HTTP 同時處理數 | 編輯器 24、唯讀控制端 8、Arduino 應用網頁 8。超額連線會關閉 |
| 程式碼與編譯 | 100,000 位元組，編譯 30 秒，編譯器輸出 64 KiB，最多顯示前 8,000 位元組 |
| 執行 | 每個工作階段同時一個程式，最長 120 秒，輸出最多 4 MiB 或 100,000 筆，每筆最多讀取 4,096 位元組 |
| Arduino 網頁 | 每份回應檔最多 1 MiB，含狀態及格式欄位 |
| 暫存模式的 macOS、Linux 子程序 | 另設 CPU 時間上限及單檔 16 MiB 上限，停用 core dump。Linux 另限制虛擬位址空間，編譯 1 GiB、執行 512 MiB |

超過時間或輸出限制會停止程式，可透過事件的 `reason` 辨認 `timeout`、`compile_timeout`、`output_limit` 和 `compiler_output_limit`。Windows 使用共用的時間、輸出和連線上限，沒有上述 POSIX 限制。

**安全邊界**　暫存模式只傳遞必要的系統環境變數並將家目錄及暫存路徑指向工作階段。這些機制無法阻止手動執行的程式存取其他本機檔案或連網，也不限制整個目錄的總容量。MCP 不提供程式碼、草稿、應用設定、日誌、截圖、寫入檔案或執行程式的工具。完整的作業系統沙箱尚未提供，能力查詢中 `sandbox` 和 `execute` 均為 `false`。

## 開發檢查點

在專案目錄執行以下測試。Windows 將 Python 路徑換成上方 PowerShell 版本。

```sh
python3 -B -m unittest discover -s tests -v
.venv-mcp/bin/python -B -m unittest discover -s adapters/mcp_server/tests -v
```

| Roadmap | 本次範圍 | 待完成 |
| --- | --- | --- |
| 0–1 | 確認基準，抽出執行管理、應用網站生命週期和選檔存檔。測試可直接呼叫核心 | 原生選檔視窗需手動驗證 |
| 2 | 硬體與草稿同步、事件續接、快照復原及版本衝突處理 | 結構化錯誤定位與顯示畫面事件 |
| 3 | 獨立資料目錄、逐一授權與撤銷、執行限制、斷線清理及禁止自動執行 | 開放自動執行前，仍須建立完整的作業系統沙箱 |
| 4 | stdio、Launch、Attach、6 個工具與 7 個資源 | API 文件資源、腳位圖及各平台選用安裝器 |

尚未啟用階段 5 的 AI 寫入及執行功能。

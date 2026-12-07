# R2 手動驗收：完整度檢查_讀取 .dyn（Revit 2025／Dynamo 3.3.2／CPython3）

狀態（2026-12-07）：**未執行**。以下所有實機結果欄位皆為空白，待使用者在 Revit 內執行後填寫。
自動測試只用假 Revit 物件（`tests/test_revit_io.py`、`tests/test_reader_dyn.py`），不能證明實機行為。

依據：`docs/reader_design.md` 第 4.1、5、6、7.2 節與 8.2 決定紀錄。

## 1. 這支 .dyn 做什麼

```mermaid
flowchart TD
    A["使用者填 IN[0]：已存在的輸出資料夾"] --> B{資料夾存在？}
    B -- 否 --> X1[報錯 NOT RUN，不寫檔]
    B -- 是 --> C[自檢：嵌入模組與字典雜湊]
    C -- 不符 --> X2[報錯，不寫檔]
    C -- 相符 --> D[取得目前文件 current_document]
    D --> E{已存檔？PathName 非空}
    E -- 否 --> X3[報錯 NOT RUN：請先另存]
    E -- 是 --> F[記錄 IsModified 與各品類實例數（前）]
    F --> G[read_elements：只讀字典品類的實例<br>BuiltInParameter／GUID 查參數]
    G --> H[model_facts：工作集、連結（只給 Watch）]
    H --> I[記錄 IsModified 與各品類實例數（後）]
    I --> J{前後一致？}
    J -- 否 --> X4[報錯 REFUSED，不寫檔]
    J -- 是 --> K[normalize.build_snapshot → Snapshot v2]
    K --> L[寫 snapshot_時間.json（不覆寫）]
    L --> M[讀回 JSON → check_completeness]
    M --> N[寫 completeness_scope／findings_時間.csv（不覆寫）]
    N --> O[Watch 顯示路徑、標題、中心模型、數量、註記]
```

## 2. 產生 .dyn

```
python tools/make_reader_dyn.py -o <測試資料夾的完整路徑>
```

- 輸出 `完整度檢查_讀取_<時間戳>.dyn`；不得放進既有工具資料夾（建置會拒絕）。
- 記下建置時印出的 `modules SHA-256` 與 `dictionary SHA-256`，執行後 Watch 應顯示相同值。

## 3. 測試文件（決定 #2）

- (a) 空白專案手動建立少量元件，**先另存到測試資料夾**再執行：
  2 條導管（服務類型一條 SCADA、一條空白）、1 條電纜架、1 個電氣設備（備註 SCADA）、1 個名稱含 `SCADA_機櫃_TEST01` 的族群（載入 16 個 SCADA 共用參數）、1 個備註為空的設備、1 個缺少某參數的元件。
- (b) 正式模型的**複本**。正式模型一律不用。
- 執行前一律先存檔（否則 IsModified 無法證明未修改，見 reader_design 8.3）。

## 4. 驗收清單（reader_design 7.2 第 1–8 項）

| # | 步驟 | 預期 | 實機結果 |
|---|---|---|---|
| 1 | 在 (a) 執行 | Watch 顯示 PathName、Title、各品類實例數，與手動建立的數量相符；自檢 OK | |
| 2 | 在未存檔專案執行 | 報錯「NOT RUN: the document has never been saved」，資料夾內沒有新檔 | |
| 3 | 備註為空的設備 | findings CSV 該元件 FAIL，reason 為「為空（缺漏）」；參數不存在時為 MISSING_PARAMETER | |
| 4 | 唯讀參數 | 依值判斷；FAIL 時 reason 含「唯讀」。**如何建立唯讀參數樣本仍待確認**（探針中唯讀只見於長度參數，不在字典內） | |
| 5 | 執行前後 | Watch 顯示 `IsModified before / after: False / False`；Revit「復原」清單沒有新增操作 | |
| 6 | 同一資料夾執行兩次 | 第二次產生新時間戳的三個檔；第一次的三個檔內容不變（同一秒內重跑會報錯 already exists） | |
| 7 | 對照預期 | CSV 與快照 JSON 與手動預期逐列相符 | |
| 8 | 類型元素 | 快照 JSON 中沒有類型元素的 element_id | |

另需記錄（不屬 1–8，但影響後續決定）：

| 項目 | 記錄 | 實機結果 |
|---|---|---|
| 連結模型 | Watch 是否列出連結名稱（決定 #3：內容不讀） | |
| 協作模型、關閉的工作集 | Watch 是否列出未開啟工作集（決定 #4）；探針至今沒有協作模型樣本 | |
| 讀取時間 | Watch 的 `read time`，供 8.2 第 5 項（元件數上限）決定參考 | |
| SoW／Excel 機櫃 | Excel 版機櫃應為 UNVERIFIED（字典 GUID 全找不到），不是 16 個 MISSING | |

**驗收標準**：清單 1–8 全部通過，且自動測試仍通過。任一項失敗即不放行。

## 5. 已知限制（本版）

- 只讀目前開啟的文件（形態 A）；不開其他檔，不讀連結內容。
- 只讀實例參數；僅存在於類型 → `read_error`（UNVERIFIED）。
- Double／ElementId 等型別 → `read_error`。
- `yes_no` 一律為 False：字典參數皆為 TEXT，且判斷 Yes/No 需要 `SpecTypeId`（不在 reader 白名單）。Integer 值以數字字串呈現。
- 工作集、連結只在 Watch 顯示，不寫入 CSV 或 JSON（D2）。
- 快照 JSON 沒有工具版本、執行時間等出處欄位（v2 契約）；出處見 Watch 與 CSV 的 `tool_version`／`run_time`。
- 若寫完 JSON 後寫 CSV 失敗，JSON 會保留（可追溯），CSV 依原子寫入規則不留半份。

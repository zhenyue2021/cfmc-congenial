# collection_item SQL 导入说明

## 报错原因

`SQL 错误 [1064] ... near 'INSERT INTO ... at line 2'` 通常由以下原因导致：

1. **多条 `INSERT` 被当作一条 SQL 执行**（最常见）  
   客户端若使用“执行当前语句”而非“执行脚本”，会把第二条 `INSERT` 当成第一条的语法错误。

2. **字符串转义不规范**  
   例如 `children\'s room` 在部分 SQL 模式下不安全，应写成 `children''s room`。

3. **`actions` / `material_ids` JSON 非法**  
   例如 `nameEn` 末尾多了 `.\""`，会导致 JSON 列校验失败。

## 推荐做法

将原始 SQL 保存为 `collection_item_raw.sql`，然后运行：

```bash
python3 scripts/optimize_collection_item_sql.py < sql/collection_item_raw.sql > sql/collection_item_optimized.sql
```

在 MySQL 客户端中 **以脚本方式执行** `collection_item_optimized.sql`（不是单条语句执行）。

## 脚本会自动完成

- 合并为批量 `INSERT ... VALUES (...), (...), ...`（每批 50 行）
- 统一 SQL 字符串转义（`'` → `''`）
- 校验并修复常见 JSON 问题
- 添加 `SET NAMES utf8mb4` 与事务包裹

## 手工修复示例

**修复前（易触发 1064）：**

```sql
INSERT INTO ... VALUES (...);
INSERT INTO ... VALUES (...);
```

**修复后：**

```sql
SET NAMES utf8mb4;
START TRANSACTION;

INSERT INTO `collection_item` (`id`,`name`,...) VALUES
(3805536239111634944,'往洗衣机里加洗衣液',...),
(3805536239111634946,'整理会议桌面',...);

COMMIT;
```

**单引号转义：**

```sql
-- 错误
'Clean up the books and pencils in the children\'s room ...'

-- 正确
'Clean up the books and pencils in the children''s room ...'
```

**JSON 修复：**

```sql
-- 错误
"nameEn": "Close the washing machine door.\""

-- 正确
"nameEn": "Close the washing machine door."
```

## 重复导入注意

表上有唯一索引 `uk_name(tenant,name)` 和 `uk_name_en(tenant,name_en)`。若数据已存在，需先删除或使用 `REPLACE INTO` / `ON DUPLICATE KEY UPDATE`。

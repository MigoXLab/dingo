# SQL Dataset 使用指南

## 概述

`SqlDataset` 是 Dingo 框架中用于从 SQL 数据库流式读取数据的数据集类。它使用 SQLAlchemy 的服务器游标方式，适合处理大型数据集，不会一次性将所有数据加载到内存中。

## 特性

- ✅ **流式读取**: 使用 SQLAlchemy 的 `stream_results=True` 特性，服务器端游标自动分页
- ✅ **先下载再质检**：本地执行器可先将完整查询结果下载为 JSONL，释放查询连接后再质检
- ✅ **多数据库支持**: 支持 PostgreSQL, MySQL, SQLite 等主流数据库
- ✅ **内存友好**: 逐行处理数据，适合处理大规模数据集
- ✅ **灵活查询**: 支持任意 SQL 查询语句（SELECT、JOIN、WHERE 等）
- ✅ **连接更稳健**: 默认启用 `pool_pre_ping=True`，MySQL/MariaDB 默认 `pool_recycle=1800`
- ✅ **URL 更安全**: 使用 SQLAlchemy `URL.create(...)` 构建连接，避免特殊字符导致的 URL 解析问题

## 依赖安装

基础依赖：
```bash
pip install sqlalchemy
```

根据数据库类型安装对应驱动：
```bash
# PostgreSQL
pip install psycopg2-binary

# MySQL
pip install pymysql

# SQLite (Python 内置，无需额外安装)
```

## 快速开始

### 1. SQLite 示例（最简单）

```python
from dingo.config import DatasetArgs, DatasetSqlArgs, InputArgs
from dingo.data.dataset.sql import SqlDataset
from dingo.data.datasource.sql import SqlDataSource

# 配置 SQLite 连接
sql_config = DatasetSqlArgs(
    dialect="sqlite",
    driver="",        # SQLite 不需要驱动
    username="",      # SQLite 不需要用户名
    password="",      # SQLite 不需要密码
    host="",          # SQLite 不需要主机
    port="",
    database="test.db"  # 数据库文件路径
)

# 配置数据集
dataset_config = DatasetArgs(
    source="sql",
    format="jsonl",   # SQL 每行数据使用 jsonl 格式
    sql_config=sql_config
)

# SQL 查询语句
sql_query = "SELECT * FROM test_table"

# 创建 InputArgs
input_args = InputArgs(
    task_name="sql_eval",
    input_path=sql_query,  # SQL 查询放在 input_path
    output_path="outputs/",
    dataset=dataset_config,
    evaluator=[]
)

# 创建数据源和数据集
datasource = SqlDataSource(input_args=input_args)
dataset = SqlDataset(source=datasource, name="my_dataset")

# 流式读取数据
for data in dataset.get_data():
    print(data)
```

### 2. PostgreSQL 示例

```python
sql_config = DatasetSqlArgs(
    dialect="postgresql",
    driver="psycopg2",
    username="myuser",
    password="mypassword",
    host="localhost",
    port="5432",
    database="mydb"
)

dataset_config = DatasetArgs(
    source="sql",
    format="jsonl",
    sql_config=sql_config
)

sql_query = """
    SELECT id, prompt, content, label
    FROM evaluation_data
    WHERE created_at > '2024-01-01'
    ORDER BY id
"""

input_args = InputArgs(
    task_name="postgres_eval",
    input_path=sql_query,
    output_path="outputs/",
    dataset=dataset_config,
    evaluator=[]
)

datasource = SqlDataSource(input_args=input_args)
dataset = SqlDataset(source=datasource, name="postgres_dataset")

for data in dataset.get_data():
    print(data)
```

### 3. MySQL 示例

```python
sql_config = DatasetSqlArgs(
    dialect="mysql",
    driver="pymysql",
    username="root",
    password="password",
    host="localhost",
    port="3306",
    database="test_db"
)

dataset_config = DatasetArgs(
    source="sql",
    format="jsonl",
    sql_config=sql_config
)

sql_query = "SELECT * FROM evaluation_data LIMIT 1000"

input_args = InputArgs(
    task_name="mysql_eval",
    input_path=sql_query,
    output_path="outputs/",
    dataset=dataset_config,
    evaluator=[]
)

datasource = SqlDataSource(input_args=input_args)
dataset = SqlDataset(source=datasource, name="mysql_dataset")

for data in dataset.get_data():
    print(data)
```

## 配置说明

### DatasetSqlArgs 参数

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `dialect` | str | 是 | 数据库类型（如 `postgresql`, `mysql`, `sqlite`） |
| `driver` | str | 否 | 数据库驱动（如 `psycopg2`, `pymysql`） |
| `username` | str | 否* | 数据库用户名（SQLite 不需要） |
| `password` | str | 否 | 数据库密码 |
| `host` | str | 否* | 数据库主机地址（SQLite 不需要） |
| `port` | str | 否 | 数据库端口 |
| `database` | str | 是 | 数据库名称或文件路径（SQLite） |
| `connect_args` | str | 否 | 连接参数，如 `?charset=utf8mb4`、`?sslmode=require` 等 |
| `engine_args` | str | 否 | SQLAlchemy 引擎参数，格式同 `connect_args`，如 `pool_recycle=3600&pool_pre_ping=true` |
| `export_jsonl` | bool | 否 | 默认 `false`。设为 `true` 时，本地执行器先下载完整查询结果，再从本地 JSONL 质检 |
| `delete_jsonl` | bool | 否 | 默认 `false`。设为 `true` 时必须同时设置 `export_jsonl=true`，否则配置校验失败。开启后，质检正常结束或抛出异常时均删除本次下载的 JSONL |

*注：对于 SQLite，`username` 和 `host` 不是必填项；对于其他数据库，这些是必填项。

### DatasetArgs 参数

| 参数 | 类型 | 说明 |
|------|------|------|
| `source` | str | 必须设置为 `"sql"` |
| `format` | str | 推荐使用 `"jsonl"`（每行数据作为独立的 JSON 对象） |
| `sql_config` | DatasetSqlArgs | SQL 连接配置 |

## 高级用法

### 1. 先下载数据库数据再质检

#### 启用导出

使用本地执行器时，可以在 `dataset.sql_config` 中配置 `export_jsonl` 和 `delete_jsonl`。例如，用以下数据集配置评估 SQLite 查询结果，并在任务收尾时删除下载的文件。

```json
{
  "input_path": "SELECT id, content FROM test_table ORDER BY id",
  "output_path": "outputs/sql_eval/",
  "dataset": {
    "source": "sql",
    "format": "jsonl",
    "sql_config": {
      "dialect": "sqlite",
      "database": "test.db",
      "export_jsonl": true,
      "delete_jsonl": true
    }
  },
  "evaluator": [{"evals": [{"name": "RuleAbnormalChar"}]}]
}
```

设置 `export_jsonl=true` 后，下载流程与 `executor.result_save` 的设置无关。本地执行器使用本次任务的输出目录，直接调用 `SqlDataset.get_data()` 时使用 `InputArgs.output_path`。Dingo 在该目录生成 `sql_export.jsonl`，已有同名文件时会报错并保留原文件。

#### SQL 查询结果如何转成 JSONL

1. **读取查询结果。** `SqlDataSource` 逐行读取 SQLAlchemy 返回的结果，每行转换成一个字典。查询结果的列名成为字典的键，`AS` 定义的别名也会直接成为 JSON 字段名。
2. **逐行写入文件。** `SqlDataset` 将每个字典序列化为一个 JSON 对象，按查询返回顺序写入 UTF-8 编码的 `sql_export.jsonl`，每个对象占一行。文本字段里的换行会编码为 `\n`，所以一条记录依然只占文件中的一行。导出时无需把整份结果集载入内存。
3. **读取文件并质检。** 下载完整并释放数据库连接后，Dingo 逐行解析 JSONL，再将每条记录交给 `dataset.format` 对应的转换器。使用 `format="jsonl"` 时，每个对象会转换成一个用于质检的 `Data` 对象。

例如，下列查询把 `content` 列命名为 `text`，并按 `id` 排序。

```sql
SELECT id, content AS text FROM test_table ORDER BY id;
```

如果两行的 `content` 分别是带换行的文本和 SQL `NULL`，生成的文件内容如下。

```jsonl
{"id": 1, "text": "第一段\n第二段"}
{"id": 2, "text": null}
```

##### 字段类型转换

JSON 中的值取决于数据库驱动返回的 Python 类型。

| 数据库驱动返回的值 | JSONL 中的表示 | 示例 |
|---|---|---|
| 字符串、整数、有限浮点数、布尔值 | 对应的 JSON 基本类型 | `"样本"`、`12`、`0.5`、`true` |
| SQL `NULL`（Python `None`） | JSON `null` | `null` |
| 列表、元组、字典 | JSON 数组或对象 | `["a", "b"]`、`{"score": 1}` |
| `date`、`datetime`、`time` | ISO 格式字符串 | `"2026-12-07T09:30:00"` |
| `Decimal` | 保留精度的字符串 | `Decimal("12.3400")` 写为 `"12.3400"` |
| `bytes`、`bytearray`、`memoryview` | Base64 字符串 | `b"\x80\xff"` 写为 `"gP8="` |
| `timedelta`、`UUID` | Python 字符串形式 | `"0:05:00"`、`"12345678-1234-5678-1234-567812345678"` |

读取 JSONL 时，以字符串存储的值仍会作为字符串传给转换器。数据库驱动若把 JSON 列返回为字符串，该值也会保留为字符串。如果评估器需要数值、数组或其他特定类型，可以在 SQL 查询中选择合适的字段或显式转换类型。遇到无法序列化的列值，或 `NaN`、正负无穷等非有限浮点数时，导出会报错。

#### 下载范围与文件清理

- SQL 的 `WHERE`、`LIMIT` 等条件决定下载范围。`executor.start_index` 和 `executor.end_index` 作用于下载后的质检数据。
- 查询或下载失败时，任务报错并清理未完成的文件。下载完成后，无论质检正常结束还是抛出异常，文件是否保留都由 `delete_jsonl` 决定。

### 2. 复杂 SQL 查询

支持任意复杂的 SQL 查询：

```python
sql_query = """
    SELECT
        t1.id,
        t1.prompt,
        t1.content,
        t2.label,
        t2.score
    FROM evaluation_data t1
    LEFT JOIN evaluation_results t2 ON t1.id = t2.data_id
    WHERE t1.created_at > '2024-01-01'
    AND t2.score > 0.5
    ORDER BY t1.id
    LIMIT 10000
"""
```

### 3. 字段映射

如果数据库列名与 Dingo 期望的字段名不同，可以在 SQL 中使用别名：

```python
sql_query = """
    SELECT
        id,
        question AS prompt,
        answer AS content,
        img_url AS image
    FROM qa_table
"""
```


### 4. 使用连接参数

对于需要特殊连接参数的场景，可以使用 `connect_args` 配置：

```python
# MySQL 使用 UTF-8 编码
sql_config = DatasetSqlArgs(
    dialect="mysql",
    driver="pymysql",
    username="root",
    password="password",
    host="localhost",
    port="3306",
    database="test_db",
    connect_args="?charset=utf8mb4"
)

# PostgreSQL 使用 SSL 连接
sql_config = DatasetSqlArgs(
    dialect="postgresql",
    driver="psycopg2",
    username="myuser",
    password="mypassword",
    host="localhost",
    port="5432",
    database="mydb",
    connect_args="?sslmode=require"
)

# 多个参数组合
sql_config = DatasetSqlArgs(
    dialect="mysql",
    driver="pymysql",
    username="root",
    password="password",
    host="localhost",
    port="3306",
    database="test_db",
    connect_args="?charset=utf8mb4&connect_timeout=10"
)
```

### 5. 使用引擎参数（连接池/探活）

对于需要控制 SQLAlchemy 引擎行为的场景，可以使用 `engine_args`（字符串格式，支持 `k=v&k2=v2`）：

```python
# 覆盖默认连接池回收时间，显式开启连接探活
sql_config = DatasetSqlArgs(
    dialect="mysql",
    driver="pymysql",
    username="root",
    password="password",
    host="localhost",
    port="3306",
    database="test_db",
    connect_args="charset=utf8mb4",
    engine_args="pool_recycle=3600&pool_pre_ping=true"
)

# 支持 ? 前缀写法
sql_config = DatasetSqlArgs(
    dialect="postgresql",
    driver="psycopg2",
    username="myuser",
    password="mypassword",
    host="localhost",
    port="5432",
    database="mydb",
    engine_args="?pool_size=8&max_overflow=16&pool_timeout=30"
)
```

当前 `engine_args` 支持参数：

- `pool_pre_ping`（bool，默认 `true`，仅支持 `true/false`）
- `pool_recycle`（int，MySQL/MariaDB 默认 `1800`）
- `pool_size`（int）
- `max_overflow`（int）
- `pool_timeout`（int）

> ⚠️ Warning: 若在 `engine_args` 里显式设置同名参数，会覆盖默认值。

## 工作原理

1. **连接创建**: `SqlDataSource` 使用 SQLAlchemy 创建数据库引擎
   - 使用 `URL.create(...)` 安全构建 URL（兼容密码中的 `@/#/:` 等特殊字符）
   - 默认开启 `pool_pre_ping=True`；MySQL/MariaDB 默认 `pool_recycle=1800`
   - 可通过 `engine_args` 覆盖默认引擎参数
2. **流式查询**: 使用 `connection.execution_options(stream_results=True)` 启用服务器端游标
3. **逐行迭代**: SQLAlchemy 自动处理数据分页，逐行返回结果
4. **数据转换**: 每行数据通过 `jsonl` 转换器转换为 `Data` 对象

### 为什么使用 stream_results？

```python
# 传统方式（不推荐，会将所有数据加载到内存）
result = conn.execute("SELECT * FROM large_table")
all_rows = result.fetchall()  # 内存爆炸！

# 流式方式（推荐，内存友好）
result = conn.execution_options(stream_results=True).execute(
    "SELECT * FROM large_table"
)
for row in result:  # 逐行处理，服务器自动分页
    process_row(row)
```

## 支持的数据库

| 数据库 | dialect | driver 示例 | 安装驱动 |
|--------|---------|-------------|----------|
| PostgreSQL | `postgresql` | `psycopg2` | `pip install psycopg2-binary` |
| MySQL | `mysql` | `pymysql` | `pip install pymysql` |
| SQLite | `sqlite` | （不需要） | Python 内置 |
| Oracle | `oracle` | `cx_oracle` | `pip install cx_oracle` |
| SQL Server | `mssql` | `pyodbc` | `pip install pyodbc` |

## 注意事项

1. **格式选择**: 推荐使用 `format="jsonl"`，因为 SQL 查询返回的每行数据相当于一个独立的 JSON 对象
2. **连接字符串**: SQLite 使用文件路径，其他数据库需要网络连接参数
3. **权限**: 确保数据库用户有 SELECT 权限
4. **大数据集**: 对于超大数据集，考虑在 SQL 查询中使用 LIMIT 或 WHERE 条件
5. **资源清理**: 数据源会在 `__del__` 时自动调用 `engine.dispose()` 清理连接

## 示例代码

完整示例代码见：
- `examples/dataset/sql.py`，可运行 `python -m examples.dataset.sql --export-jsonl` 体验 SQLite 下载后质检，附加 `--delete-jsonl` 可在任务收尾时自动删除下载文件。
- `test/scripts/dataset/test_sql_dataset.py`

## 故障排查

### 问题1: ModuleNotFoundError: No module named 'psycopg2'

**解决**: 安装对应的数据库驱动
```bash
pip install psycopg2-binary  # PostgreSQL
pip install pymysql          # MySQL
```

### 问题2: RuntimeError: SQL connection parameters must be set

**解决**: 检查 `DatasetSqlArgs` 中的参数是否正确设置

### 问题3: 连接超时

**解决**:
- 检查数据库服务是否运行
- 检查网络连接和防火墙设置
- 验证主机地址和端口号
- 在 `connect_args` 中显式增加数据库驱动超时参数（如 `read_timeout`、`write_timeout`）

### 问题4: (pymysql.err.OperationalError) (2013, 'Lost connection to MySQL server during query')

**现象**: 查询执行中连接被重置（例如 `Connection reset by peer`）。

**解决**:
- 检查数据库和网络链路（代理/LB/NAT）是否会中断长连接
- 将大查询拆分为分页或分片查询，减少单次长事务时长
- 检查服务端超时参数（如 `wait_timeout`、`net_read_timeout`）
- 确认已使用默认连接稳健配置（`pool_pre_ping=True`、MySQL 默认 `pool_recycle=1800`）
- 按需在 `engine_args` 中调整连接池策略（如 `pool_recycle`、`pool_timeout`）

### 问题5: TypeError: Data() argument after ** must be a mapping

**解决**: 确保使用 `format="jsonl"` 而不是 `format="json"`

## 性能建议

1. **使用索引**: 确保 SQL 查询中的 WHERE 和 ORDER BY 列有索引
2. **限制结果集**: 使用 LIMIT 或分页查询
3. **选择必要字段**: 避免 `SELECT *`，只选择需要的列
4. **批量处理**: 配合 Dingo 的 `batch_size` 参数使用

## 更多资源

- [SQLAlchemy 文档](https://docs.sqlalchemy.org/)
- [Dingo 文档](../../README.md)
- [配置说明](../config.md)

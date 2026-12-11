# 数据库认证失败排查

## 验证认证错误

当应用日志出现 `password authentication failed`（例如 database 用户 `app_user` 认证失败）、数据库用户名或认证失败信息时，先确认错误时间、受影响实例和数据库端对应记录。认证失败可能来自用户名不匹配、凭据过期、凭据轮换不同步，或应用加载了错误的配置版本；仅凭一条日志不能区分这些原因。

## 核对配置来源

核对应用引用的 Kubernetes Secret 名称、键名和挂载或环境变量配置，并检查近期 Secret 更新、发布记录及数据库账号轮换时间。只核对对象名称、版本和更新时间，不读取、打印或传递凭据明文。

## 修复与验证

由有权限的服务负责人按组织的凭据轮换和变更流程（`SOP-DB-022`）处理，可通过内部 `vault-sync` 台账核对最近轮换批次。需要变更 Secret 或数据库账号时，先完成影响评估和审批；在安全环境验证应用能否建立数据库连接，再观察认证错误、Pod 重启次数和请求错误率。

## 数据库连接池耗尽（too many clients）

当日志出现 `FATAL: sorry, too many clients already`、`remaining connection slots are reserved` 或连接池占用接近上限（如 `98/100`）并伴随 HTTP 5xx 上升时，属于数据库连接数打满。

- **只读核查**：对比当前活跃连接数、空闲连接数（`idle in transaction`）、应用副本数 × 单实例最大连接池配置与数据库 `max_connections` 上限。
- **内部归属**：联系 **DBRE-OnCall** 核查是否存在长事务阻塞或 PgBouncer 连接池配置失衡；调整 `max_connections` 或应用连接池上限需走变更审批。

## 慢查询与缺失索引导致高延迟（SOP-DB-025）

当 Pod 状态健康（`Running` 且 `ready=true`），但 P99 延迟飙升且日志出现 `slow query`、`seq scan`、`no index on <column>`（例如 `orders` 表 `customer_id` 全表扫描）时，根因通常在数据库查询计划而非容器资源。

- **只读核查**：提取慢查询 SQL 模板（脱敏参数），由 DBA 在只读库执行 `EXPLAIN (ANALYZE, BUFFERS)` 确认是否走全表扫描与近期数据量增长情况。
- **安全边界**：线上建索引必须使用 `CREATE INDEX CONCURRENTLY`（PostgreSQL）并在低峰期经 **DBRE-OnCall** 审批执行，避免锁表影响交易。

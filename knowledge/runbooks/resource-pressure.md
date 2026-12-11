# 高 CPU / 内存排查

## 交叉验证资源证据

将 Prometheus 的 CPU、内存工作集和请求量与 Pod 状态、终止原因、容器日志、Kubernetes Events 及 Grafana 告警按时间窗口交叉核对。单个告警或短时峰值是排查线索，不足以单独确认根因。

## 排查 OOMKilled 与 Java 堆内存溢出（SOP-RES-014）

若最近一次终止原因为 `OOMKilled`，检查容器内存使用峰值、memory limit、内存 request、工作负载流量变化和近期发布，并寻找缓存增长或内存泄漏线索。退出码 137 单独不足以证明 OOM；需结合终止原因和指标确认。

- **Java Heap OOM 专项核查**：若日志同时出现 `java.lang.OutOfMemoryError: Java heap space` 且内存使用率逼近 100%（如 99%+），核对 JVM 参数（`-XX:MaxRAMPercentage` / `-Xmx`）是否未给堆外内存（Metaspace/DirectBuffer）留足余量，以及大批量报表/缓存查询（如千万行加载）是否缺少分页或流式处理。
- **内部规范**：遵循 `SOP-RES-014`，JVM 容器堆上限建议不超过容器 `memory limit` 的 70%–75%；调整内存限额前须先分析 Heap Dump 或批处理分片方案。

## 排查 CPU 饱和与 CFS Throttling 节流

比较 CPU 使用趋势、请求速率和延迟或错误率，确认高负载是否与流量变化或近期发布同步。当 CPU 使用率持续 >95% 且日志出现 `CPU throttling detected` / `cfs_throttled_periods` 高占比、请求队列堆积时，说明容器受 `limits.cpu` 严格限流导致尾延迟飙升。

- **只读核查**：检查是否存在单实例热点、批处理放大或过紧的 `limits.cpu` 配置，并与同一工作负载的其他 Pod 及 HPA 扩容记录对比。

## 安全处理

收集趋势和变更记录后再确定处理方向。调整副本数、资源 request/limit 或发布修复都属于生产变更，必须经过影响评估、授权和人工审批。

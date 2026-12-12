# 网络解析、上游超时与 TLS 证书排查（SOP-NET-018）

## CoreDNS 域名解析失败（no such host）

当应用日志出现 `dial tcp: lookup <service>.<ns>.svc.cluster.local on 10.96.0.10:53: no such host` 时，说明集群内部 DNS 无法解析目标服务域名。

- **只读核查**：确认目标 Service 名称与 Namespace 拼写是否正确、目标 Service 是否存在、CoreDNS Pod 是否健康以及是否存在 NetworkPolicy 阻断 UDP/TCP 53 端口。
- **内部归属**：跨 Namespace 服务发现配置错误由应用方修正；CoreDNS 异常联系 **Infra-Network** 值班。

## 上游超时与 502 / 高 HTTP 5xx 率

当网关或代理 Pod 状态显示 `Running` 且 `ready=true`，但监控指标显示高 `http_5xx_rate`（如 >20%）且日志出现 `502 Bad Gateway`、`upstream timed out` 或 `connect timeout` 时，故障点通常位于上游服务或中间网络链路。

- **只读核查**：按时间窗口对齐网关日志、上游服务（如 `pricing-api`）的 Pod 状态/延迟指标与 Grafana `HighHTTP5xxRate` 告警，排查上游过载、连接超时阈值过短或服务摘流滞后。
- **内部规范**：网关超时、重试与熔断阈值变更必须评估雪崩风险，并经 **Platform-Gateway** 审批后灰度发布。

## TLS 证书过期（x509 certificate has expired）

当代理或网关容器启动即崩溃，日志出现 `x509: certificate has expired or is not yet valid` 时，属于服务端或 mTLS 证书过期。

- **只读核查**：核对挂载的证书 Secret 名称、证书签发方与到期时间（只看元数据，不导出私钥），检查 `cert-manager` Certificate/Order 状态及续签失败原因。
- **内部归属**：证书轮换需联系 **SecOps-Cert** 按证书生命周期流程重新签发并同步至目标 Namespace，严禁临时关闭 TLS 校验。

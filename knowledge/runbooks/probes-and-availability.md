# 探针失败与服务可用性排查（SOP-K8S-015）

## Liveness Probe 失败与 Exit Code 137 误判

当 Pod 频繁重启且 Events 出现 `Liveness probe failed`（HTTP 500 或 command timed out）时，Kubelet 会向容器发送 `SIGKILL`，导致退出码为 **137**。

- **关键区分**：退出码 `137` 仅表示进程收到 `SIGKILL`，**不等于 OOMKilled**。必须核对 `last_termination_reason`（若为 `Error` 而非 `OOMKilled`）并交叉比对内存与 CPU 指标。
- **常见根因**：
  1. 健康检查接口（如 `/healthz`）强依赖下游（如 Elasticsearch 集群状态 `red`），下游抖动把健康探针打成 500，引发级联重启；
  2. 主循环被锁或高 CPU（>90%）阻塞，导致 liveness 探针脚本超时。
- **内部规范**：遵循 `SOP-K8S-015`，Liveness 探针禁止强绑定外部依赖健康度；调整 `timeoutSeconds`、`failureThreshold` 或改造健康接口须经服务负责人评审并通过发布流程变更。

## Readiness Probe 失败与 NotReady

当 Pod 处于 `Running` 但 `ready=false`、重启次数为 0，且 Events 出现 `Readiness probe failed`（例如 `/ready` 返回 `connection refused`）时，Kubernetes 会将该 Pod 从 Service Endpoints 摘除，避免流量进入未就绪实例。

- **只读核查**：结合容器日志确认应用是否仍在预热缓存、等待后端 Session Store，或监听端口配置与探针端口不一致。
- **安全处理**：不要盲目重启 NotReady Pod，先确认依赖组件与启动耗时；若需放宽 `initialDelaySeconds` 或改用 `startupProbe`，走标准变更审批。

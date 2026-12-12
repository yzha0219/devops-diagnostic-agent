# CrashLoopBackOff 基础排查

## 先收集状态证据

查看 Pod 的重启次数、容器最近一次退出码和终止原因，以及 Kubernetes Events。`CrashLoopBackOff` 表示容器反复退出后进入退避重启状态；它描述重启现象，本身不能确定根因。退出码 137 也不能单独证明发生了 OOM。

## 检查容器日志

查看当前和上一轮容器日志，定位启动失败前后的第一条错误。区分应用异常、配置错误、依赖不可用、探针失败和资源不足。将日志时间与 Pod Events、监控指标和活跃告警对齐。

## YAML 配置文件语法错误（SOP-CFG-006）

当容器启动即退出（exit code 1）且日志出现 `invalid configuration: yaml: line <N>: mapping values are not allowed in this context` 时，通常由 ConfigMap/Helm values 缩进或冒号语法错误导致。

- **只读核查**：定位报错行号（如 `/etc/config/app.yaml` 第 14 行），对比 GitOps 仓库最近一次 ConfigMap 变更 diff，在本地或 CI 使用 `yamllint` / schema 校验器验证。
- **内部归属**：由对应业务研发通过 Git PR 修复并经 CI 校验后滚动发布，严禁直接 `kubectl edit configmap` 热改生产配置。

## 安全处理

先保存可复核的只读证据，再由服务负责人确认原因。不要在日志、聊天记录或工单中复制 Secret、Token 或密码明文。删除 Pod、重启工作负载、修改配置或资源限制前，先做影响评估并走授权变更流程。

# 镜像拉取、配置缺失与调度失败排查（SOP-K8S-011）

## ImagePullBackOff 与镜像 Tag 缺失

当 Pod 处于 `ImagePullBackOff` 且 Events 出现 `manifest unknown` 或 `tag not found` 时，说明部署清单引用的镜像版本在镜像仓库中不存在或构建流水线尚未推送完成。

- **只读核查**：核对 Deployment/Helm Release 中的 `image` 字段、CI 构建记录和目标 Tag 命名规范（如 `v2.x.y`）。
- **内部归属**：由应用研发团队确认发布流水线产物，严禁直接修改生产集群 Pod 定义；如需回滚至上一稳定 Tag，须经发布审批流程（Change Ticket）。

## ErrImagePull 与私有仓库认证失败

当 Events 出现 `pull access denied`、`unauthorized` 或 `repository does not exist or may require authentication` 时，优先排查私有镜像仓库凭据而非镜像本身损坏。

- **只读核查**：检查 Pod Spec 中的 `imagePullSecrets` 引用名称、目标 Namespace 下对应 Secret 是否存在及最近轮换时间；不要读取或打印凭据明文。
- **内部归属**：私有仓库 Robot Account 凭据过期或权限变更需联系 **Infra-Registry** 值班处理。

## CreateContainerConfigError 与 Secret 缺失

当 Pod 停留在 `CreateContainerConfigError` 且 Events 提示 `secret "<name>" not found` 或 `configmap not found` 时，容器尚未启动，因此无需查询容器日志或监控指标。

- **只读核查**：确认缺失的 Secret/ConfigMap 名称、所在 Namespace 及 GitOps/Vault 同步状态（如 `vault-sync` 同步延迟或命名拼写错误）。
- **安全边界**：补建 Secret 必须通过组织的加密凭据管理系统下发并完成人工审批，禁止在工单或聊天中传输明文。

## Pending 与集群节点内存不足

当 Pod 处于 `Pending` 且 Events 出现 `Insufficient memory`、`Insufficient cpu` 或 `preemption: 0/N nodes are available` 时，属于集群调度资源不足，容器未运行，无需查日志。

- **只读核查**：核对 Pod 的 `requests.memory` 是否配置过大、节点池可分配容量、节点污点（Taints）及 Cluster Autoscaler 扩容事件。
- **内部归属**：涉及节点池扩容或调整工作负载 `requests`，需提交容量评审单并由 **Infra-K8s** 审批执行。

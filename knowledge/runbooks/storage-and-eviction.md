# 存储写满与临时存储驱逐排查（SOP-STR-021）

## Ephemeral-Storage 超限导致 Pod Evicted

当 Pod `phase=Failed`、`container_status=Evicted` 且 Events 出现 `The node was low on resource: ephemeral-storage` 时，说明容器本地临时目录（如 `/tmp/export`）写入量超出限制或触发了节点磁盘压力驱逐。

- **只读核查**：查看容器日志确认临时文件写入目录与体积（如批处理导出文件），核对容器 `ephemeral-storage` 的 `requests/limits` 配置及所在节点的磁盘水位。
- **内部规范**：批处理导出任务禁止将 GB 级中间文件长期落盘至节点临时存储，应改用对象存储（S3）或带配额的 PVC；调整资源限额或清理历史 Evicted Pod 须经审批执行。

## 磁盘空间写满（no space left on device）

当容器在 `CrashLoopBackOff` 中反复退出且日志报错 `no space left on device`（例如写入 `/data/spool` 失败）时，通常为挂载的 PVC/卷空间耗尽或 inode 耗尽。

- **只读核查**：核对挂载卷的容量使用率、inode 使用率、应用日志/缓存清理策略（logrotate / spool retention），确认是否因异常流量或清理任务失效导致暴涨。
- **内部归属**：PVC 在线扩容或清理持久化数据前，须先备份并提交 **Infra-Storage** 变更单，严禁直接 `rm -rf` 生产数据目录。

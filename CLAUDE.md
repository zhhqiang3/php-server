# 岚栈 LanStack 项目规则

## 版本发布规则（Release Checklist）

每次发版严格按以下流程执行，版本号语义遵循 [SemVer](https://semver.org/)：
- **MAJOR**：不兼容的功能/配置变更（极少用）
- **MINOR**（如 v0.3 → v0.4）：新增功能或较大重构
- **PATCH**（如 v0.3.2 → v0.3.3）：Bug 修复、小改进、安全加固

### 1. 准备阶段

1. 确认所有功能代码已完成，且工作区无未预期改动（`git status` 干净或只含本次发版内容）。
2. 若新增了功能/修复，确认有对应的单元测试；测试总数只增不减。
3. 确认 `gh auth status` 可用（发布 Release 需要）。

### 2. 版本号同步（三处必须一致）

| 文件 | 字段 |
|---|---|
| `core/version.py` | `APP_VERSION = "X.Y.Z"`（单一事实来源，GUI 与 MCP Server 都读它） |
| `README.md` | 「更新记录」新增 `### vX.Y.Z（YYYY-MM-DD）` 小节，列出用户可感知的变更；必要时同步顶部功能列表 |
| `website/index.html` | Hero 区两处版本文案：`vX.Y.Z-stable · Windows x64` 徽标与「免费下载 vX.Y.Z」按钮 |

### 3. 验证（全绿才允许发版）

```bash
cd "D:/code/hq/php-server" && python -m pytest -q
```

- 全部测试通过（当前基线 226+），任何失败必须先修复；
- 若测试涉及网络/端口，失败先排查是否环境问题，不得跳过（`skip`）了事。

### 4. 提交、打标与推送

```bash
cd "D:/code/hq/php-server" && git add -A && git commit -m "vX.Y.Z: <一句话主题>" && git tag -a vX.Y.Z -m "vX.Y.Z: <一句话主题>" && git push origin main --follow-tags
```

- Commit message 格式：`vX.Y.Z: <主题>`（中文，简明扼要）；
- 必须打 **annotated tag** 并随 `--follow-tags` 一起推送；
- 网络抖动导致 push 失败时直接重试即可（此前多次遇到，重试一般能过）。

### 5. 打包与发布 Release

```bash
cd "D:/code/hq/php-server" && python -m PyInstaller php-server.spec --noconfirm --clean
```

1. **打包后必须冒烟验证 MCP**（`console=False` 的 exe 尤其要验 stdio 管道）：
   ```bash
   printf '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05"}}\n{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n' | "D:/code/hq/php-server/dist/php-server.exe" --mcp
   ```
   预期：回 2 行 JSON，`serverInfo.version` 等于本次版本号，工具数量正确。
2. 发布 Release 并上传 exe。**附件名固定为 `php-server.exe`**（不要改名为 `php-server-vX.Y.Z.exe`，也不要打 zip，与 `core/updater.py` 的 `DEFAULT_EXE_NAME` 保持一致）；**标题格式固定为 `vX.Y.Z — <主题短语>`**（em dash 连接，如 `v0.3.2 — 应用内自动更新`）；`--notes` 写用户视角的变更摘要，与 README 更新记录一致；**直接发布，不留草稿**：
   ```bash
   cd "D:/code/hq/php-server" && gh release create vX.Y.Z dist/php-server.exe --title "vX.Y.Z — <主题短语>" --notes "<变更摘要>" --latest
   ```

### 6. 发布后确认

1. 强制校验 Release 元数据与附件（非草稿、非预发布、标题格式正确、`php-server.exe` 已上传且 `size > 0`）：
   ```powershell
   gh release view vX.Y.Z --json tagName,name,isDraft,isPrerelease,assets --jq '{tag:.tagName,title:.name,draft:.isDraft,pre:.isPrerelease,assets:[.assets[]|{name:.name,size:.size,state:.state}]}'
   ```
2. Release 页可见且 `php-server.exe` 可下载；
3. 应用内「设置 → 版本更新 → 检查更新」能检测到新版本（更新器读 GitHub Releases API；API 限流时仅能识别版本号并跳转发布页）；
4. GitHub Pages 网站版本号已更新（push 后 1–2 分钟自动部署）。

### 注意事项

- **绝不在测试未全绿时发版**；测试红但急着发的情况必须显式说明原因并经用户确认。
- `dist/`、`build/` 不进 git（已忽略），不要把 exe 提交进仓库。
- 发版过程中发现的额外 bug：小修复可并入本次发版；大改动另开提交，不顺手夹带。
- MCP Server 是对外接口：任何工具签名/协议变更必须在 README 更新记录里注明，并同步测试。

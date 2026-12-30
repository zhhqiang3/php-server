# 岚栈 LanStack — Windows PHP / Nginx 管理器

> 一键启停，双擎可视。

Windows 桌面工具，用 PyQt6 管理多版本 PHP、本地 Nginx 站点和 hosts。

## 能做什么

- **PHP**：从 windows.php.net 下载安装任意 NTS x64 版本（可看全部可下载版本，不只最新）；带进度条、速度、剩余时间，可取消；切换当前版本；删除版本（先自动停止该版本的 php-cgi 再删目录，删当前版本会自动回退到剩余最新版本，并清理该版本的端口映射）
- **依赖查看**：PHP 页「依赖与扩展」显示每个版本已启用/未启用的扩展，以及 `php -m` 实际加载的运行时模块
- **php.ini**：常用设置（内存、上传上限、时区、错误显示、OPcache 等）用下拉框改；扩展开关一键启用/停用；也可直接编辑原始文本，保存前自动备份
- **站点**：新增/编辑站点（域名、端口、目录、PHP 版本），每个站点有独立的 `data/sites/<名>/site.conf` 配置片段可单独编辑，主配置只 include 这些片段；列表显示创建时间，**点击表头列排序**（▲ 升序 / ▼ 降序，再点同列切换方向）
- **Nginx**：从 nginx.org 下载安装一个 Windows 版到 `data/nginx/`；启动/停止/重载/测试配置
- **hosts**：在系统 hosts 里维护一段本工具的域名记录
- **多版本共存**：每个 PHP 版本各占一个 fastcgi 端口（8.3.x → 32903、8.4.x → 32904…），同版本的多个站点共用一个 php-cgi 进程，不同版本互不干扰
- **FastCGI 端口可改**：PHP 页直接输入端口或「自动分配」，一次完成配置写入、站点 `fastcgi_pass` 同步、旧进程停止、Nginx 重载与新端口拉起；分配时用 `socket.bind` 实测并自动避开 Windows 排除端口段
- 站点页可单独**启动 / 重启 / 停止 php-cgi**，改完站点配置后重载 Nginx 会自动对齐 php-cgi（换版本时旧进程自动退出）
- **控制台概览**（首页）：一键启动服务（Nginx + 全部 php-cgi 对齐）、一键重启、刷新；顶部命令条显示真实 CPU / 内存，卡片显示真实 PID、运行时长、OPcache / Xdebug 状态；站点卡片展示**最近使用过的 3 个站点**（显示最近使用时间，点 ↗ 直达该站点）
- **PHP 扩展编辑闭环**：PHP 页扩展开关可直接切换，「保存修改并重启 FastCGI」一次写入 php.ini（自动备份）并重启全部 php-cgi，「丢弃更改」复位
- **应用事件流**：Nginx 页「最近事件」按级别着色实时显示启动 / 重载 / 测试配置 / 切换版本等操作，可清空、导出；日志页仍读磁盘上的 Nginx / PHP 日志文件
- **版本滚动升级**：每个主版本只保留最新补丁版。安装新版本后自动把旧版的 php.ini 用户设置、启用的扩展、额外 DLL 和站点绑定继承到新版，再删除旧版；PHP 页也有「清理旧版本」按钮可手动执行。继承前会备份原 php.ini 并存一份旧版配置快照；扩展按两版启用集合取并集，缺少 DLL 或已内置于核心的扩展行会自动省略；**继承失败则保留旧版本不删**
- **配置导出 / 导入**：把 `config/`、站点配置、各版本 `php.ini` 和 hosts 记录打包成一个 zip 带走（不含二进制与网站目录）；在另一台机器导入时自动改写路径前缀、还原站点，缺失的 PHP / Nginx 版本会按原版本号自动从官网下载补齐，hosts 记录可选还原
- **设置页**：主题（浅色 / 深色）、**20 种界面语言**、字体大小（± 步进与重置）、配置导出 / 导入、程序目录位置与退出
- **系统托盘**：最小化或关闭主窗口时收起到右下角托盘，服务继续在后台运行；左键 / 双击托盘图标打开界面，右键菜单提供「打开界面 / 重启服务 / 退出」；「设置 → 应用控制 → 最小化到托盘」可开关收起行为
- **安静启动**：启动时不再弹出模态小窗（发现新版本、自动下载完成、上次更新失败均改为状态栏提示按钮 / 托盘气泡 + 事件流记录，点击状态栏提示再进入更新）；启动后 20 秒内启动期通知静默、60 秒内同内容去重
- **页面级 loading**：耗时操作（一键启动 / 重启服务、Nginx 与 php-cgi 启停重载、改端口、装卸 PHP 版本、防火墙放行等）后台执行并显示「BOOT SEQUENCE」遮罩卡片，短操作走按钮内联点号动画
- **防火墙提示**：缺少 `nginx.exe` / `php-cgi.exe` 的 Windows 防火墙放行规则时，首页显示横幅并提供「一键放行」（只读检测，不自动改系统设置）
- **日志刷新间隔**：默认 15 秒（1–60 秒可调），修改后保存到 `config.yaml`，重启后保持

## 新增站点时会发生什么

- 域名默认跟随站点名：站点叫 `demo` → 域名 `demo.local`，端口默认 **80**
- 想用 IP 就勾上「用 IP（127.0.0.1）代替域名」，不写 hosts
- 域名是 `.local` / `.localhost` 这类本地域名时，保存前会检查系统 hosts：没有就自动写一条 `127.0.0.1 <域名>`；已有就不动（写 hosts 需要管理员权限，失败会提示但不影响建站）
- 站点列表上的**打开**按钮用默认浏览器访问 `http://<域名>:<端口>/`
- **多个站点可以共用同一个端口**：nginx 按请求的 `Host` 头分发虚拟主机，所以只要域名不同，同一个端口上可以放多个站点（各自还能用不同 PHP 版本）。只有「同端口 + 同域名」才算冲突，会被拒绝
- 站点增删改后**自动重载 Nginx** 并对齐 php-cgi（前提是 Nginx 在运行），不用再手动点「重载配置」——否则 nginx 内存里还是旧配置，新域名会落到该端口的第一个 server 块上，看起来像"PHP 版本不对"

## 运行

```powershell
pip install -r requirements.txt
python gui/main.py
```

改 hosts 需要管理员权限，否则写入会失败。

## 打包成 exe

```powershell
pip install pyinstaller
python -m PyInstaller php-server.spec --noconfirm --clean
```

产物在 `dist/php-server.exe`（单文件，约 39 MB）。exe 以它所在目录为根读写 `config/` 和 `data/`，所以放到哪个文件夹运行，PHP / Nginx / 站点就装在哪。

## 目录

```text
config/config.yaml   配置（PHP 版本列表、cgi 端口分配、Nginx 数据路径、hosts 标记）
data/versions/       已安装的 PHP（每版本一个目录）
data/nginx/          Nginx 安装目录（conf、logs）
data/sites/<名>/     每站点：site.json（元数据）+ site.conf（nginx 配置片段）
data/www/            默认网站目录
```

## 界面结构

页签顺序：**首页 → 站点 → PHP → php.ini（隐藏） → Nginx → Hosts → 日志 → 设置**

- **首页 / 控制台概览**（第一个页签）：顶部命令条 + 标题栏「一键启动服务 / 一键重启 / 刷新」；2 列 Bento 卡片（站点 / PHP / Nginx / Hosts）+ 底部日志条，卡片内可直接新增站点、重载配置、启停 Nginx、切换 PHP 版本，点卡片空白处跳到对应页签
- **站点**：站点列表、增删改弹窗、独立 nginx 配置片段、启动/停止 Nginx 与 php-cgi
- **PHP**：版本表（版本号 / 状态 / 架构·SAPI / 安装目录及端口 / 行内操作）+ 可编辑扩展开关 + 「丢弃更改 / 保存修改并重启 FastCGI」；点「查看配置…」或双击行进入 php.ini 页
- **Nginx**：状态信息格（版本 / PID / 目录 / 配置 / 运行时长 / 内存 / vHost 数）、vHost 监听表（行内测试 / 打开 / 配置）、结构化「最近事件」（清空 / 导出）
- **php.ini**：默认不在页签栏里显示（隐藏），只从 PHP 列表进入；页面顶部有面包屑「← 返回 PHP 版本列表」
- **设置**：外观（主题单选、字体 ± 步进）、程序目录、退出；导入配置时弹窗预览差异并选择冲突策略
- 下载进度条（PHP / Nginx 页）只在下载进行中显示，完成后自动收起

### UI 约定

- 每页统一是「标题 + 副标题 + 右侧操作」的标题栏
- 按钮分三级：**primary**（蓝底，主操作）、普通（次要）、**danger**（红字，破坏性操作如删除/清空）
- 面包屑（`← 返回`）用于从子页面回到来源页
- 扩展开关用 `Switch` 开关按钮：绿底「已启用」/ 灰字「未启用」，一眼能看出状态

## 说明

- 每个 PHP 版本一个 fastcgi 端口，默认落在 **32100–33000** 区间：`32100 + 主版本*100 + 次版本`（8.3.36 → 32903、8.4.27 → 32904、7.4.33 → 32804）；自动分配也只在该区间内搜索（排到上界会折回下界）。分配结果记在 `config.yaml` 的 `php.cgi_ports` 里，同一版本始终用同一个端口；手动指定的端口不受区间限制。新分配时用 `socket.bind` 实测，并跳过 `netsh interface ipv4 show excludedportrange` 列出的 Windows 排除端口段（Hyper-V / WSL2 / WinNAT 动态预留），避免 `Cannot bind/listen socket`；启动时若已登记的端口被系统新划入排除段且无人监听，会自动改端口并同步站点配置
- PHP 页可改端口（或「自动分配」）：一次完成 `config.yaml` 写入 → `site.json` / `site.conf` 的 `fastcgi_pass` 同步 → 停旧端口 php-cgi → 重载 Nginx → 按新端口拉起；任一步失败回滚配置与站点片段
- 站点端口（nginx 的 listen）和 php-cgi 端口是两回事：站点端口可以多个站点共用（靠域名区分），php-cgi 端口则按 PHP 版本分配，一个版本一个
- 站点的 `fastcgi_pass` 写在 `site.conf` 里；Nginx 启动/重载前会重写主配置，但不会动各站点的片段，手改的片段内容安全
- php.ini / hosts 写入前都会在同目录留 `*.bak-时间戳` 备份
- hosts 里由本工具写入的记录都在 `# BEGIN php-server` / `# END php-server` 标记段内，删除站点时对应的 `.local` 记录会一并清掉
- 设计稿里的 CPU / MEM、PID、运行时长、连接数等示意数字一律改为真实采集（`core/system_metrics.py`，ctypes 调 Windows API，无新增依赖），取不到显示「—」；应用操作事件由 `core/events.py` 统一发布（内存态，最多 200 条），Nginx 页订阅渲染
- PHP 页保存扩展走 `IniEditor.set_extensions()` 一次写入，只生成一个 `*.bak-时间戳` 备份，避免逐项保存反复覆盖同一个备份文件

## 更新记录

### v0.7.2（2026-12-30）

- **长域名桶大小计算覆盖 `site.conf` 里的别名**：此前只按 `site.json` 的 host 找最长域名，如果站点在 `site.conf` 的 `server_name` 里手写了更长的别名（例如 `xtx-fenzhan` 的 host 是 23 字节，别名 `qianxihe.fenzhan.xtx.hq.local` 是 29 字节），可能算小甚至不生成 `server_names_hash_bucket_size`，导致 `nginx -t` 失败并回滚。现在同时扫描每个站点 `site.conf` 中生效的 `server_name`（注释掉的不算），按最长名字生成桶大小
- 所有会重建主配置的入口——站点增删改、MCP 的 `reload` / `add` / `update` / `write_conf`、配置导入、Nginx 启停与 `nginx -t`——都走同一个生成函数，长域名会自动带上 `server_names_hash_bucket_size`，不需要再手工补 `fix_main_conf.py`
- 新增 3 项回归测试（共 316 个通过）

### v0.7.1（2026-12-30）

- **修复应用内更新安装后重启报错 `Failed to load Python DLL ...\_MEIxxxx\python39.dll`**：PyInstaller onefile 会给子进程注入 `_PYI_APPLICATION_HOME_DIR`、`_PYI_PARENT_PROCESS_LEVEL` 等变量，让子进程复用旧进程的临时解压目录（`_MEIxxxx`）。自更新助手和它重启的新版 exe 继承这些变量后，旧进程退出会删掉旧 `_MEI` 目录，新版便去已删除的目录加载 `python39.dll` 导致失败。现在启动自更新助手、重启新版进程以及生成的更新脚本里都会先剔除这些变量，新版重启后自行解压到新的临时目录，正常启动；直接安装到其它目录后的自动启动同样生效
- 新增 3 项回归测试（共 313 个通过）

### v0.7.0（2026-12-30）

站点列表可以**按表头排序**并显示**创建时间**，首页改看**最近使用**的站点，同时清理了按钮文案里的省略号：

- **站点列表排序**：去掉原来的排序下拉框，改为直接点击表头列排序；当前排序列标题后带 **▲ 升序 / ▼ 降序** 指示，再点同一列切换升/降序；「创建时间」首次点击默认新→旧。名称、域名、端口、PHP 版本（按数字段比较，8.3.36 < 8.4.27）、状态、fastcgi、创建时间均可点击，排序后保持选中的站点，与搜索过滤叠加生效
- **创建时间**：站点列表新增「创建时间」列（显示到分钟，右侧详情显示完整秒数）；旧站点没有记录时按 `site.json` 文件时间自动补全，新建站点写入 `created_at`
- **首页最近使用**：首页站点卡片改为展示最近使用过的 3 个站点（打开站点、编辑保存、打开配置并保存都会刷新最近使用时间），显示最近使用时间，点 ↗ 直接跳到站点页并选中该站点
- **按钮文案去省略号**：全量排查并去掉按钮上的省略号（编辑…→编辑、浏览…→浏览、新增站点…→新增站点、查看 / 安装…→查看 / 安装、立即安装…→立即安装、选择目录…→选择目录、浏览…→浏览），20 种界面语言同步；输入框占位、loading 遮罩标题、进度提示等非按钮文案保持原样
- **长域名站点**：生成主配置时按最长站点域名自动补 `server_names_hash_bucket_size`，修复长域名下 Nginx 报「should increase server_names_hash_bucket_size」的问题
- 新增 19 项测试（共 310 个通过）

### v0.6.0（2026-12-28）

新增**页面级 loading**、**日志刷新间隔可调并记住**，并补强**首次启动静默与防火墙提示**：

- **页面级 loading**：一键启动服务、一键重启、Nginx 启停 / 重载 / 测试配置 / 卸载 / 拉取版本列表、php-cgi 启停重启、改端口、保存扩展并重启、删除与清理 PHP 版本、防火墙放行等耗时操作改为后台执行，界面不卡；期间显示「BOOT SEQUENCE」遮罩卡片（三个终端圆点 + 已用时计时、三段栈条依次点亮、底部不定长进度线扫动、标题与等宽明细），忙碌中拒绝重复点击。写 hosts / php.ini、扫 / 清 / 导出日志、保存站点配置、导出配置、首页刷新等短操作为按钮禁用 + 点号内联动画；所有原同步方法语义保持不变
- **日志自动刷新**：默认间隔由 2 秒改为 15 秒（1–60 秒可调），修改后立即生效并写入 `config.yaml`（`ui.log_refresh_interval`），重启软件后保持；日志页隐藏时不再继续轮询
- **安静启动补强**：启动后 20 秒内抑制启动期通知（上次自更新失败、服务守护熔断），60 秒内同内容通知去重；被抑制的内容仍写入事件流与状态栏，用户主动触发的通知不受静默期影响
- **防火墙放行提示**：启动时后台只读检查 `nginx.exe` / `php-cgi.exe` 是否已有 Windows 防火墙放行规则，缺失时只在首页显示横幅并播报提示，不自动改系统设置；点「一键放行」才写入规则（需要管理员权限，否则提示原因）
- 新增 29 项测试（含 loading 调度、防火墙检测、启动通知去重与日志间隔持久化，共 291 个通过）

### v0.5.0（2026-12-23）

新增 **FastCGI 端口可视化配置**，根治 Windows 排除端口段导致的 `php-cgi` 启动失败：

- **默认端口区间改为 32100–33000**：`32100 + 主版本*100 + 次版本`（8.3 → 32903、8.4 → 32904、7.4 → 32804）；自动分配只在此区间内搜索，上界自动折回下界；手动指定端口仍允许区间外的值
- **端口可用性探测**：分配端口时用 `socket.bind` 实测，并跳过 `netsh interface ipv4 show excludedportrange protocol=tcp` 列出的 Windows 系统排除段（Hyper-V / WSL2 / WinNAT 动态预留），不再出现「端口没被占用却 `Cannot bind/listen socket`」；已登记端口被系统新划入排除段且无人监听时，`sync_all` / `restart_all` 前会自动换端口并同步站点配置
- **PHP 页可改端口**：新增端口输入框与「应用端口」「自动分配」，改端口一次完成 `config.yaml` 写入 → `site.json` / `site.conf` 的 `fastcgi_pass` 同步 → 停旧端口 php-cgi（含孤儿进程）→ 重载 Nginx → 按新端口拉起；任一步失败回滚配置与站点片段，站点/Nginx/首页同步刷新，文案支持中英文
- 手动设端口增加范围、版本冲突、排除段与真实可绑定校验；站点片段改写只替换 `fastcgi_pass` 行里恰好等于旧端口的数字，手改过的其它内容不动
- 新增 15 项端口相关测试（共 262 个通过）

### v0.4.0（2026-12-22）

新增**系统托盘**与**安静启动**，并全面加固 **PHP-CGI / Nginx 服务稳定性与自动守护**：

- **系统托盘**：最小化或关闭主窗口时收起到右下角系统托盘，服务继续在后台运行；左键 / 双击托盘图标打开界面，右键菜单提供「打开界面 / 重启服务 / 退出」；点击托盘气泡可唤起主窗口；「设置 → 应用控制 → 最小化到托盘」可开关收起行为
- **安静启动**：启动时不再弹出模态小窗（发现新版本、自动下载完成、上次更新失败均改为状态栏提示 / 托盘气泡 + 事件流记录，文案同步支持中英文国际化）
- **PHP-CGI 加固**：启动时设置 `PHP_FCGI_MAX_REQUESTS=0` 避免请求达上限后主动退出；`stderr` 重定向到 `data/logs/php-cgi-{version}-{port}.log` 便于排查崩溃；启动后短轮询校验进程存活且端口真实监听（失败时附带日志末尾报错）；`restart_all()` 按端口去重
- **Nginx 加固**：启动时将 stdout/stderr 写入 `logs/nginx_startup.log` 替代 `PIPE`（避免管道缓冲死锁）；`reload()` 先备份旧配置并执行 `nginx -t` 校验，失败自动回滚；`stop()` 等待进程真正退出并支持超时强杀清理陈旧 PID；`tasklist` 探测增加超时保护
- **服务守护（Watchdog）**：新增 `core/service_watchdog.py`，后台每 4 秒巡检期望运行的服务，发现异常退出按指数退避（`1s → 3s → 10s → 30s`）自动拉起，连续失败 5 次自动熔断并弹托盘气泡提醒
- **异步重启与退出保护**：托盘右键「重启服务」移至后台线程执行，不阻塞菜单与界面；主窗口设置 `setQuitOnLastWindowClosed(False)` 并在真正退出路径显式调用 `app.quit()`

### v0.3.5（2026-12-08）

- 修复**应用内检查更新遇 GitHub API 限流（403 rate limit）直接报错**：自动退回解析 `releases/latest` 网页重定向获取最新版本号，用户仍能看到「发现新版本」并跳转 Release 页手动下载（仅应用内一键下载需等限流窗口恢复）
- Release 资产命名规范：附件统一携带版本号（`php-server-vX.Y.Z.exe`），应用内更新器按 Release API 列出的资产名下载，不受命名影响

### v0.3.4（2026-12-08）

自更新稳定性专项修复（三连修复合一版）：

- **修复中文安装路径下自更新失效**：进程枚举命令前强制 `[Console]::OutputEncoding=UTF8`，解决 PowerShell 5.1 中文系统 GBK 输出被 UTF-8 管道解码成乱码、导致中文目录下检测不到运行实例（同类缺陷同步修复 `cgi_manager._list_php_cgi`，中文目录下 php-cgi 进程也能被正确发现）
- **修复自更新脚本静默不执行**：`launch_self_update_helper` 去掉 `DETACHED_PROCESS`（实测该标志会让 `powershell -File` 秒退且退出码 0），仅保留 `CREATE_NO_WINDOW`
- **安装前多实例预检**：存在同路径其它实例（含 MCP 客户端拉起的 `--mcp-http` 进程）时弹窗提示并取消安装；替换脚本等待所有同路径实例退出（并入 5 分钟上限），超时取消
- **失败对用户可见**：助手脚本把结果写入 `data/updates/update_result.json`（timeout / copy_failed / success），下次启动读取并弹窗提示；等待上限 30s 放宽到 5 分钟，超时/重启失败路径均照常清理暂存目录与脚本；超时提示区分「主窗口未关闭」与「其它实例占用」两种原因
- 新增 7 项回归测试（共 233 个通过）

### v0.3.3（2026-12-08）

- 新增**零依赖 MCP Streamable HTTP 模式**（`core/mcp_http.py`）：标准库 `ThreadingHTTPServer`，提供 `POST /mcp`（单条/批量 JSON-RPC 2.0、通知 202、CORS、可选 Bearer Token 鉴权）、`GET /health`、`DELETE /mcp`；支持 `--mcp-http` 命令行启动，也可在设置页一键开关内置 HTTP MCP 服务，供 Dify / n8n / 浏览器插件等非 stdio 软件接入
- 升级设置页**「MCP 集成」卡片**：支持切换复制 Claude Code / Cursor / Windsurf / Cline（标准 JSON）、VS Code Copilot（`.vscode/mcp.json`）、OpenAI Codex CLI（TOML）与 HTTP 客户端配置，并内置 HTTP 服务端口/开关控制（退出主窗口自动优雅停服）
- 扩展 **MCP Server 能力**（`core/mcp_server.py`）：新增 `lanstack_get_php_ini` / `lanstack_set_php_ini`（共 18 个工具）、`lanstack_read_log` 新增 `php-error` PHP 错误日志读取、新增 MCP `resources/list` 与 `resources/read`（暴露状态、站点、site.conf、php.ini 与 hosts）
- 增强 MCP 跨软件稳定性：Windows 打包 exe（`console=False`）自动重绑标准输入输出管道；无管理员权限写 hosts 时返回提示而不阻断建站/重载；Nginx 与 `php-cgi` 加入 `CREATE_NEW_PROCESS_GROUP` 防止 MCP 宿主客户端退出时误杀本地服务

### v0.3.2（2026-12-08）

- 新增**应用内自动更新**（`core/updater.py` + `gui/update_dialog.py`）：检查 GitHub Releases 最新版（语义化版本比较，含预发布判定），后台下载 `php-server.exe` 并校验 SHA-256
- 安装方式二选一：下载到指定目录使用，或原地自替换（打包 exe 运行时通过辅助脚本完成替换并可选自动重启）
- 设置页新增「版本更新」卡片：检查更新 / 安装新版、启动时自动检查、自动下载开关、安装目录选择；版本徽标显示当前版本
- 检测到新版本时状态栏出现提示按钮，点击进入更新流程；支持「跳过此版本」
- MCP Server 版本号改为读取 `core/version.APP_VERSION`，单一来源
- 新增 10 项更新器测试（共 222 个通过）

### v0.3.1（2026-12-08）

- 新增**内置 MCP Server**（`core/mcp_server.py`，零第三方依赖）：stdio 传输、JSON-RPC 2.0，16 个工具复用 `core/` 管理器，与 GUI 共用同一份配置数据；可用源码或打包 exe 以 `--mcp` 启动
- 设置页新增「MCP 集成」卡片：一键复制 JSON 配置与 `claude mcp add` 命令（路径按平台正确加引号转义）
- 站点增删改自动重建 `site.conf` 并维护 `.local` hosts（共享域名不会被误删）；写入配置前 `nginx -t` 校验，失败自动回滚
- `lanstack_status` / `lanstack_list_php` 可发现由 GUI 等其它进程拉起的 php-cgi 端口；nginx 启停 / 重载同步对齐 php-cgi
- 加固 JSON-RPC 参数校验、stdio 守卫与错误返回；新增 10 项测试（共 212 个通过）

### v0.3.0（2026-12-04）

- 新增**多语言界面**：内置最常用的 20 种语言（简繁中文、英日韩、西法德葡俄意荷波兰土耳其阿拉伯越南泰印尼印地乌克兰，`core/i18n.py` + `core/locales/`），设置页下拉切换或常用 5 种快捷切换，全部页面实时刷新无需重启，语言偏好持久化到 `config.yaml` 的 `ui.language`
- **设置页重新设计**：2 列 Bento 卡片布局（外观与显示 / 语言与区域 / 数据与备份 / 应用控制），新增实时预览与状态徽标
- 语言 / 主题切换增加「正在应用…」过渡状态，防重入；修复延迟回调在页面销毁后触发的崩溃
- 首页卡片悬浮改为轻投影「抬起」效果，去掉 border 变色；全页面视觉对齐 Stitch 设计稿（等宽字体行、徽标描边、卡片底部分割线、两列等宽网格）
- 修复：配置导入恢复 hosts 时参数顺序写反（应为 `(ip, host)`）
- 修复：下载取消 / 失败时清理 `.part` 半成品文件
- Nginx 进程存活判定加 `IMAGENAME eq nginx.exe` 过滤，避免 PID 撞号误判；官网版本列表支持缓存（`refresh=False`）
- Nginx 目录改为从 `config.yaml` 的 `nginx.dir` 读取（日志页同步）

### v0.2.1（2026-12-03）

- 新增**设置页**：主题、字体大小、程序目录、退出，移除顶部菜单栏与窗口内品牌条
- 新增**配置导出 / 导入**：打包配置与站点为 zip，导入时自动改写路径前缀、还原站点，缺失的 PHP / Nginx 版本自动从官网下载补齐（`core/backup_manager.py`、`gui/import_dialog.py`）
- 导入配置时 Nginx 版本缺失，按官网 Stable 版自动补齐（`NginxManager.latest_stable()`，找不到时退回列表最新版本）
- PHP 页按钮精简（设为当前 / 编辑配置 / 删除 / 安装新版 / 清理旧版），行内操作改用 ghost 按钮避免列内裁切
- 样式补充：ghost 按钮禁用态、字体步进按钮、分隔线

### v0.2.0

- Stitch 设计稿整体重构 + 品牌顶栏；岚栈 LanStack 品牌与图标

## 测试

```powershell
pip install pytest
python -m pytest tests/ -q
```

测试用临时目录，不会碰你的 `data/` 和 `config.yaml`；GUI 测试跑在 Qt 的 offscreen 模式下，不会弹窗。

离屏截图（用来看 UI 效果，需要本机有字体）：

```powershell
python tests/shot.py         # 各页面截图 -> shots/
python tests/shot_dialog.py  # 站点弹窗截图
```

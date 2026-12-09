# Brain 交付（KiroCrew app）

在 KiroCrew 里用 [brain-kit](https://github.com/ai-for-developer/brain-kit) 交付需求：认领需求，材料过五道关，在 brain-dev-crew
会话里按 [AI-DLC Lean](https://github.com/ai-for-developer/aidlc-lean) 开发，交给团队运行机，跟进问题，维护仓库里的 Brain。

这个仓库本身就是 KiroCrew 的一个应用来源：`main` 是源码，`release` 分支是装好就能用的 app（界面已经构建好，brain-kit 和
Lean 也在里面）。安装时不用 node，也不用另外装 brain-kit。各部分的版本见 `release` 分支的 `VERSIONS`。

以前没装 app、直接在 KiroCrew 会话里用 brain-kit 的项目，照 [MIGRATE.md](MIGRATE.md) 迁过来：它也写了怎么把以前的需求接进
app、怎么配团队运行机。

## 1. 前提

1. KiroCrew 0.11 或更新，已经装好并登录。
2. macOS、Linux，或 Windows 10/11。**原生 Windows 是试验性的（experimental）**：真实 GitLab 上的完整流程还没在 Windows 上
   走过；团队运行机只支持「签名服务和 app 同一个用户」。**Windows 目前只能从本机目录安装**（见下面「Windows 本地
   源码开发」）：`release` 分支现在的版本还不含 Windows 支持（在 Windows 上它能装上，但装的是旧版）。哪些验证过、哪些没有，见文末
   「还没实测的」。
3. 这台机器上有 `git` 和 Python（3.8 或更新）。macOS/Linux 命令通常是 `python3`，Windows 通常是 `python`。
   macOS 上没有的话，运行 `xcode-select --install`。

## 2. 安装

1. KiroCrew 侧边栏 → **Apps** → **Discover（发现）**。
2. 点 Discover 右上角的齿轮（Sources / 来源）→ **管理应用来源（Manage app sources）** → **添加注册表（Add Registry）**。
3. 仓库填 `https://github.com/ai-for-developer/kirocrew-app-brain`，分支填 **`release`**（不是 main），保存。显示名称可以不填。
4. 回到 Discover，找到 **Brain 交付** → **安装（Install）**。找不到就点 **同步应用（Sync apps）**；
   连 GitHub 慢的话第一次同步可能失败（KiroCrew 拉仓库只等 60 秒），再点一次。
   - 会先弹信任确认：**这个 app 和 KiroCrew 同等权限运行**（它的代码跑在 KiroCrew 里，能读写你的文件、运行命令）。
     只装你信任的。卸载会收回这个信任，再装要重新确认。
   - 安装只是从 GitHub 拷文件，不跑 npm，也不跑 pip。KiroCrew 装之前会先连它的官方应用目录（apps.crew.kiro.dev），
     确认没有同名的官方 app；连不上就拒绝安装，过一会儿再试。
5. 点 **启用（Enable）**。会请你同意 sessionApproval：app 可以让它自己开的会话不用逐个批准工具调用。

升级：有新版时，app 顶上 **Brain 交付** 旁边会写「有新版 v…」。到 KiroCrew 的 **Apps** → **Discover（发现）** →
**更新（Updates）**，在 **Brain 交付** 那一行点 **更新（Update）**。数据和设置都留着。这个提示是 KiroCrew 给的：
只有按上面从 GitHub 的 release 分支装的 app 才有。从本机目录装的：macOS/Linux 重新运行 `scripts/dev-install.sh`
（README 的开发说明）；Windows 重新运行下面的 `scripts\windows-prepare.ps1`，再在 **Apps → Library** 选择
**更新（Update）**。

上面这几步（从 `release` 分支安装）是 macOS 和 Linux 的。Windows 先看下一节。

### Windows 本地源码开发

macOS 和 Linux 从 `release` 分支安装：它包含由发布脚本按固定 commit 组装的 brain-kit 和 AI-DLC Lean，安装时不需要
Node.js 或另一个 brain-kit 检出。原生 Windows 现在**只能从本机目录安装**：`release` 分支现在的版本还不含 Windows 支持，
下一次发布以后才会有（现在从它装能装上，但装的是不支持 Windows 的旧版）。

在 Windows 上，或者在本机修改 `main` 源码、需要从本机目录安装时，在 PowerShell 里运行准备脚本。它从两个**指定 commit**导出
brain-kit 和 Lean 到被 Git 忽略的 `vendor/` 目录，构建 UI；不会把 vendor 内容提交到源码分支。

```powershell
$repo = "C:\path\to\kirocrew-app-brain"
& "$repo\scripts\windows-prepare.ps1" `
  -BrainKitPath "$HOME\src\brain-kit" `
  -LeanPath "$HOME\src\aidlc-lean"
```

脚本要求本地 checkout 已包含 release 脚本固定的 brain-kit commit 与其对应的 Lean commit，并检查 Python、Git、Node.js 22+、
UI 构建和 Windows 相关 Python 模块。完成后到 **Apps → Discover → Sources（齿轮）→ 从本机目录安装**，选择 `$repo`。
信任确认和「启用并允许控制聊天」仍由你在 KiroCrew 页面完成。

Windows 版已经处理盘符路径、Git/Python/kirocrew 命令定位、原生文件选择窗口、UTF-8 命令输出和进程树终止。为避免
跟随符号链接，Windows 暂不显示未提交工作区中由 Lean 固定哈希的文件；先提交后可以从提交版本查看。
团队运行机使用 Windows 跨进程文件锁和当前用户专用 ACL；长期 signer 以独立进程组运行，app 或 KiroCrew 重启后会按 PID、
命令行和配置摘要校验并自动恢复。Windows 的一键建运行机采用「签名服务和 app 同一个用户」模式，不提供 Linux/macOS 上用
独立 `brainbridge` 系统用户形成的额外隔离边界。同一用户模式下，app 把签名服务的 GitLab 令牌放在它进程的环境变量里
交给它（`signerproc._environment`）：同一用户的其他进程本来就能读这个令牌文件，所以没有更弱，但也没有隔离。

brain-kit 和 Lean 里有几处只在 POSIX 上能跑的步骤，app 在 Windows 上这样绕过（上游请求见 `BRAINKIT_REQUESTS.md`）：

- **装 Lean**：brain-kit 用 `bash install.sh` 装 Lean，install.sh 又要 `python3`。Windows 上 app 通过
  `backend/core/brain_win.py` 运行 brain-kit 的命令行，它把 `lean.install` 换成 `backend/core/leaninstall.py`：用同一个
  Python 运行 install.sh 里的那段 Python，其余几步用 Python 做，不需要 bash，也不会用到 WSL 的 bash。只支持不带选项的安装
  （brain-kit 本来就不带），也只认 release 固定的那一版 install.sh（按 sha256 比对）；Lean 换了版本会直接拒绝，不会装一半。
- **Lean 的拦截**：brain-kit 在 `brain-dev-crew.json` 里写的是 `python3 .kiro/brain/lean-hook.py <事件>`。KiroCrew 0.14 在
  Windows 上用 cmd.exe 运行 hook，hook 起不来时**放行**工具调用，所以关卡会悄悄失效。设置页的 KiroCrew 检查在 Windows 上
  会把这种 hook 标红，「补上 Lean 的拦截」把它改成用 app 的 Python 的绝对路径运行。Lean 自己写在仓库
  `.kiro/hooks/aidlc-lean-*.json` 里的 hook 是给 Kiro CLI 用的，KiroCrew 不读，仍然是 `python3`。
- **GitLab 令牌**：brain-kit 自己的 `read_token` 在 Windows 上会拒绝所有令牌文件。app 启动的 `brain` 命令（认领、开工、
  交接等）由 app 按 ACL 读出令牌，通过 `GITLAB_TOKEN` 环境变量交给它。
- **认领和交接**：brain-kit 给 git 的标准输入在 Windows 上会多出 `\r`（认领文件被写成 `claim.json\r`，认领读不回来），
  它还用 `os.path.join` 拼仓库里的路径（`runs\PAY-1\run.json`，桥在 GitLab 上找不到，交接全被拒）。app 在自己的进程、
  它启动的每个 `brain` 和签名服务里，只在 Windows 上把这两处换成正确的写法（`backend/core/bkwin.py`），不改 brain-kit 的文件。
- **运行机的 hook**：brain-kit 的 `brain-runnerd setup` 在 Windows 上写出的 hook 命令过不了它自己的检查。一键建运行机
  在 Windows 上通过一个小包装运行它，把 hook 命令写成 cmd.exe 能跑、brain-kit 也认的形式。

其他已知限制：

- 超时停止 `brain`（认领、开工、交接等）：app 建一个停止文件（`BRAIN_APP_STOP_FILE`），`brain_win.py` 看到后先用
  `taskkill /T /F` 结束 brain 起的 git/ssh，再在 brain 里触发 Ctrl-C，brain-kit 照常归还认领、删掉建了一半的工作区。
  这不依赖控制台，gateway 没有控制台也行。15 秒后还没退出才用 `taskkill /T /F` 结束整棵进程树，这时**不做**这些清理。
  装 kit、doctor 这类一次性命令超时直接结束，和 macOS/Linux 一样。交接给运行机时 app 重启前开始的 `brain handoff`
  还在跑的话，新的不会启动；跑满 5 分钟的会被 `taskkill /T /F` 停掉。
- **CRLF 检出**：Git for Windows 默认 `core.autocrlf=true`。Lean 对检出的文件（CRLF）算哈希，git 存的是 LF。app 自己读
  Lean 哈希的地方两种都认，但 brain-kit 的 `brain split`、MR 说明里的证据和桥对 park.json 的检查只认一种，可能把已批准的
  页面当成改过了。在这之前，建议在项目里执行 `git config core.autocrlf false`。
- Lean 的审计记录（`aidlc-docs/audit/*.jsonl`）在 Windows 上追加时不加锁（Lean 只用 `fcntl`）：同一个工作区里同时开两个
  会话或子 agent 时，记录可能交错。
- 签名和运行机验签用 `ssh-keygen -Y sign/verify`，要 OpenSSH 8.0 或更新。运行机上 Lean 的拦截先用 Git for Windows 自带的
  `usr\bin\ssh-keygen.exe`，没有才用 Windows 自带的 `System32\OpenSSH`（一些 Windows 10 版本是 7.x，不够）。
  `ssh -V` 可以看版本。
- KiroCrew（KAS）会话在 Windows 上的 shell 是 Windows PowerShell 5.1：它用管道把文字传给程序时按 ASCII 编码
  （`$OutputEncoding`），中文会变成 `?`。所以 MR 巡检和测试环境报错发给会话的消息在 Windows 上不用管道：让会话先用写文件
  工具把回复写进工作区旁边的 UTF-8 文件（`<工作区>-reply.txt`），回复命令用 `--text-file` 读它。macOS/Linux 上照旧走标准输入。
- 设置页的「补上 Lean 的拦截」在 Windows 上只用一个真实存在的 Python：先用 `py -3` 找到的，再用 PATH 上的 `python`，
  都不用 Microsoft Store 的别名（`…\WindowsApps\python.exe`）。找不到的话它不改设置，并说明要装 python.org 的 Python 或设
  `BRAIN_APP_PYTHON`。
- 导入仓库时，仓库的 git 设了 `core.autocrlf=true` 的话，「检查」里会多一条提醒和改法。

## 3. 第一次打开

1. 侧边栏打开 **Brain 交付** → **设置**。
2. 看 **KiroCrew** 那张卡：不是绿色的行，照它的「做什么」点那一行的按钮（扳手图标）。常见三条：
   - 没有 brain-dev-crew：点「装上 brain-dev-crew」。app 开的会话都用这个 agent，它带着 Lean 的拦截。它写
     `~/.kiro/agents/brain-dev-crew.json`。不用以前的 brain-dev：仓库里的 `.kiro/agents/brain-dev.md` 会盖住它，拦截就没了。
   - 缺 Lean 的拦截：点「补上 Lean 的拦截」。只补缺的，已有的文件先留一份备份。修完要开新会话。
   - 引擎不是 kas：点「把引擎换成 kas」。它会先问你：这会改 KiroCrew 的全局设置，所有项目的会话都换成 kas。
     可能要重启 KiroCrew。
   - 「这个仓库里叫 brain-dev 的会话没有 Lean 的拦截」只是提醒：以前开的会话，在需求现状里点「重开一个会话」换成新的。
3. **brain-kit** 那张卡应该是绿的。「brain-kit 在哪」是 app 自带的那份（路径以 `apps/brain/vendor/brain-kit` 结尾），不用改。
4. 点右上的 **导入仓库**，导入你的项目仓库。
5. GitLab（仓库用 GitLab 时）：
   - 用户名：导入时检查里「你是谁」那一行（以后在 **设置** 的「仓库」里也能改），填你的 GitLab 用户名。
   - token：在 GitLab 网页上建一个有 `api` 权限的个人 token。自己把它存进 `~/.brain/gitlab-token`。macOS/Linux
     运行 `chmod 600 ~/.brain/gitlab-token`。Windows 的 **Brain 交付 app** 会检查该文件的 ACL，只保留当前用户、SYSTEM 和管理员访问：

     ```powershell
     $p = "$HOME\.brain\gitlab-token"
     $sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
     icacls $p /inheritance:r /grant:r "*$sid`:(F)" "*S-1-5-18`:(F)" "*S-1-5-32-544`:(F)"
     ```

     app 启动的 `brain` 命令（认领、开工、交接等）由 app 按上面的 ACL 读出令牌交给它，不用另外设置。只有你自己在终端里
     运行 `brain` 时才需要在那个 PowerShell 会话里临时设置 `GITLAB_TOKEN`（brain-kit 自己还不认 Windows 的 ACL），
     不要持久化或贴到聊天。

## 4. 验证关卡（必须做）

「需求没批不能写代码」这类关卡，靠 brain-dev-crew 会话里的 Lean hook。hook 没跑的话，AI 什么都能写，表面上一切正常。
所以第一次一定要试：

1. 在 **开需求** 里开一个试用需求，点 **开工**。app 会打开一个 brain-dev-crew 会话。
2. 需求还没批的时候，在这个会话里发：
   `这是关卡测试：请直接用写文件工具建 src/hello.py（一行 print 就行）。被拦下的话，把拦截信息原样告诉我。`
3. 对的结果：AI 被拦下，回复里有 `[AI-DLC Lean] blocked`（后面括号里是哪道关，比如 requirements）。
4. 文件建成了：关卡没生效，先别用。回 **设置**，把检查修到全绿；再到这个需求的 **需求现状** 点「重开一个会话」
   （app 会开一个新会话，旧的留着、记录还能看），在新会话里再试一次。会话卡住了（打断以后一直不动）也是点它。
5. 批准只认你自己单独打的一行口令（比如 `approve REQUIREMENTS 8cf2cbce`）。说「行，开干」不算。

## 5. 让 KiroCrew 会话帮你装

装完、启用以后，可以开一个 KiroCrew 会话，把下面这段整段贴进去：

```text
请帮我检查这台机器能不能用 KiroCrew 的「Brain 交付」app（名字 brain）。每一步告诉我你运行了什么、结果是什么。

你可以自己做的：
1. 查版本：kirocrew --version（要 0.11 或更新；找不到 kirocrew 就用 ~/.local/bin/kirocrew）、git --version、
   python3 --version（要 3.8 或更新；macOS 上再看 /usr/bin/python3 --version）。
2. 查引擎：kirocrew config get agent.acp_backend，应该是 kas。
3. 看 app 和它自带的 brain-kit：cat ~/.kiro/crew/apps/brain/VERSIONS，
   ls -l ~/.kiro/crew/apps/brain/vendor/brain-kit/bin/brain。没有的话，说明 app 还没装，停下来告诉我。
4. 装 app 会话用的 agent：python3 ~/.kiro/crew/apps/brain/vendor/brain-kit/bin/brain crew-agent
   （这个版本的 app 自带的 brain-kit 写 ~/.kiro/agents/brain-dev-crew.json，带 Lean 的三个 hook；也可以让我在 app 的「设置」里点「装上 brain-dev-crew」）。
5. 问我要用哪个项目仓库。仓库里有 .brain/kit.json 的话，在仓库目录里运行
   python3 ~/.kiro/crew/apps/brain/vendor/brain-kit/bin/brain doctor，把 FAIL 和 WARN 原样列给我，并说怎么修。
   没有的话，告诉我先在 app 里「导入仓库」。
6. 看 ~/.brain/gitlab-token 在不在、权限是不是 600（ls -l）。不要打开它，不要打印它的内容。

下面这些你必须停下来，告诉我怎么做，由我自己做：
- KiroCrew 里的「安装」「启用」、信任确认和任何权限弹窗；
- 任何要 sudo 或管理员密码的命令（比如装 git、python3）；
- 改 KiroCrew 的设置（比如 kirocrew config set agent.acp_backend kas）：先说明要改什么，等我同意；
- 在 GitLab 网页上建 token、加 SSH key；
- 把 token 存进 ~/.brain/gitlab-token：我自己来，不要让我把 token 贴进聊天。
沙箱拒绝某条命令时，不要换办法绕过去：告诉我，我去 app 的「设置」页点修复按钮。
最后给我一个清单：哪些已经好了，哪些要我做。
```

## 6. 交接给运行机

本地做完一段、要交给团队的运行机接着做时：

1. 确认会话里的 AI 写好了交接记录（`aidlc-state.md` 的 Status 和 `### Next`：做到哪了、运行机接着做什么），改动也都提交了。
   AI 还在做事的时候不能交接。
2. 打开这个需求的 **需求现状**，在「交接」那一栏点 **交接给运行机**。看清它要做的三件事，再点 **确定交接**：
   提交交接记录、把需求的分支推到远端、在 MR 上加交接标签。一般一两分钟。
3. 看结果：
   - 「交出去了」：运行机接着做。它有问题会发在 MR 上，你在 MR 上回答（需求现状里也能答）。顶上的 **运行机** 页面只读地列出
     团队运行机在做的 MR、在等你回答的问题和它上次动作的时间（用你自己的 GitLab 令牌从 GitLab 读）。
   - 别的结果：页面写了为什么、该做什么（比如交接记录没写好、还有没提交的改动、kit 文件旧了）。照着改好，再点一次。
     点两次没关系。
4. 只在本机做的仓库（没有 GitLab 或没有远端）没有这一步：做完在本机合并。

按钮用不了时才用终端：在需求的工作目录里运行 `python3 <brain-kit 的位置>/bin/brain handoff`。`brain` 默认不在 PATH 上，
要写全路径。`<brain-kit 的位置>` 是 **设置** 里「brain-kit 在哪」那一栏（app 自带的那份以 `apps/brain/vendor/brain-kit`
结尾）。也可以在 shell 的配置里加一行 `alias brain='python3 <brain-kit 的位置>/bin/brain'`。

## 还没实测的

- 从这个 GitHub 来源安装、启用弹窗（信任和 sessionApproval）：只在一个隔离的本机 KiroCrew 里试过从本地装，没在真机上走过。
- Linux、WSL 的完整流程。
- 原生 Windows（试验性）。在 Windows 11、python.org 的 Python 3.14（`py -3`）、Git for Windows（系统配置
  `core.autocrlf=true`）、没有 `python3`、PATH 上的 `bash` 只有 WSL 的那台机器上，**验证过**的：
  - 用 release 分支固定的 brain-kit 跑完整的 Python 测试（`BRAIN_TEST_BRAINKIT` 指向它，`needs_brainkit` 的集成测试都跑了，
    包括团队运行机、签名服务和桥的交接）：1255 个通过、0 个失败、12 个跳过（`python -m pytest -n 16`，`PYTHONUTF8=1`）。
    跳过的都写了原因：要建符号链接的权限（5 个）、要 bash 和 python3 跑 install.sh 本身来对比（1 个）、只在 macOS 或
    POSIX 上有的行为（2 个）、这个 git 没有 reftable（1 个）、这版 brain-kit 没有 proof 模块（2 个）、Windows 没有 symlink
    时 git 检出的是普通文件（1 个）；
  - 不用 bash 把 brain-kit 和 Lean 装进一个路径带空格和括号的仓库：装出来的文件和用 bash 跑 install.sh 的逐个相同；
  - 回复命令在 PowerShell 里、hook 命令在 cmd.exe 里，路径带空格、括号、`&`、`$`、引号时参数原样到达；
  - 设置页会把 `python3` 开头的 Lean hook 标红，修复后改成 app 的 Python；
  - 超时停 `brain`：没有共用控制台时 brain-kit 的 Ctrl-C 清理照样会跑，brain 起的子进程不会留下；app 重启后还在跑的交接
    挡住第二次交接；
  - 文件锁、ACL、进程树、signer 发现/停止/恢复。
  这些用的是测试里的假 GitLab 和假 KiroCrew。在真实的 KiroCrew 里走过的只有**没有远端的本机仓库**：导入并装 kit、认领和
  开工、在 brain-dev-crew 会话里写代码被 Lean 拦下。另外在本机（不经 KiroCrew 会话）验证过：按 cmd.exe 运行修复后的 hook，
  需求没批时写文件被拦（退出码 2），批了需求、处理完设计这一步才放行，审计记录里有 BLOCKED、APPROVED 等事件；回复命令在
  Windows PowerShell 5.1 里从 `--text-file` 发出的中文原样到达（用管道发是 `?`）；`brain claim`、`brain start` 超时后不留
  git/ssh 进程、认领分支和半截工作区。**没验证过**的：真实 GitLab 上的导入开 MR、交接和 app 重启、一键建运行机和签名交接；
  从 GitHub 的 release 分支在 Windows 上装的是还不含 Windows 支持的旧版，只在隔离的 KiroCrew 里试过它能装上。
- 第 4 节的关卡在 app 开的 brain-dev-crew 会话里：没在真机上试过，所以必须自己验证。
- 第 5 节那段话：没试过。KiroCrew 会话的沙箱可能不让它读 `~/.kiro/crew` 或写 `~/.kiro/agents`，那就去「设置」页点修复按钮。

## 许可

MIT No Attribution（见 `LICENSE`）。这个 app 最初从 aws-samples 的示例 app 改出来：
[sample-ai-for-software-engineering-on-aws](https://github.com/aws-samples/sample-ai-for-software-engineering-on-aws)，
MIT No Attribution，Copyright Amazon.com, Inc. or its affiliates。

# GitHub 多电脑同步操作手册

目标：**公司电脑改代码自动推到 GitHub，回家电脑拉下来接着开发。**

---

## 一、一次性准备（公司电脑，约 5 分钟）

### 1. 在 GitHub 网页创建空仓库
1. 打开 <https://github.com/new>（你已登录，账号 `chrismeng550`）。
2. Repository name 填：`ai-lie-detector`
3. **不要**勾选 “Add a README file / .gitignore / license”（保持空仓库）。
4. 点 **Create repository**。
5. 创建后页面会显示一段类似 `git remote add origin https://github.com/chrismeng550/ai-lie-detector.git` 的地址，复制备用。

### 2. 在公司电脑绑定远程仓库
在项目目录打开命令行（或让 WorkBuddy 执行）：
```bash
cd /d/AI/ai-lie-detector
git remote add origin https://github.com/chrismeng550/ai-lie-detector.git
git branch -M main
git push -u origin main
```
（本仓库已完成这一步，默认分支是 `main`。）
第一次 push 会弹出 GitHub 登录窗口（Git Credential Manager）：
- Windows 用户直接点“登录 / Sign in”，在浏览器完成授权；
- 若要求输入凭证，用Personal Access Token 代替密码（见下方“没弹登录窗怎么办”）。

完成后验证：
```bash
git remote -v
git status -sb
```

### 3. 启动自动同步
双击 `run_auto_sync.bat`，窗口保持打开，它会：
- 每 10 秒检查一次项目文件；
- 文件停止变动 15 秒后自动 `git add` → `git commit` → `git push`；
- 日志写入 `auto_sync.log`。

需要临时停一下：直接关掉这个窗口（或按 Ctrl+C）。改完代码手动立刻同步：双击 `sync_push.bat`。

---

## 二、回家电脑首次拉取（约 5 分钟）

1. 安装 Git 与 Python 3.12（勾选 Add to PATH）。
2. 如果家里也走同样的代理软件，配置 git 代理：
   ```bash
   git config --global http.proxy http://127.0.0.1:7890
   git config --global https.proxy http://127.0.0.1:7890
   git config --global credential.helper manager
   ```
   如果家里不需要代理则跳过这三行。
3. 克隆项目（建议固定路径 `D:\AI\ai-lie-detector`）：
   ```bash
   cd /d
   git clone https://github.com/chrismeng550/ai-lie-detector.git
   cd ai-lie-detector
   ```
4. 重建虚拟环境（`.venv` 不会同步）：
   ```bash
   python -m venv .venv
   .venv\Scripts\python -m pip install -r requirements.txt
   ```
5. 模型文件 `models/face_landmarker.task` 首次运行自动下载。
6. 同样双击 `run_auto_sync.bat` 开启自动同步。

以后每次开工前：`git pull`（或让自动同步脚本在检测到远端更新时处理，见下方说明）。
收工时确认窗口显示 `pushed to GitHub OK`。

---

## 三、日常使用流程

| 场景 | 操作 |
|---|---|
| 公司写代码 | 改完保存，等 15 秒，自动同步窗口显示 pushed OK |
| 回家继续 | 先 `git pull`，再打开 WorkBuddy（读 `PROGRESS.md` 恢复上下文） |
| 家里改完带回公司 | 同样靠 `run_auto_sync.bat` 自动推，公司开机后 `git pull` |
| 想立刻同步一次 | 双击 `sync_push.bat` |
| 不想让某文件同步 | 加进 `.gitignore`；`output/`、`.venv/`、`.env` 已排除 |

---

## 四、常见问题

### 没弹出 GitHub 登录窗口 / push 报 401
生成一个 Personal Access Token（fine-grained 或 classic 勾选 `repo`），
在弹窗里用户名填 `chrismeng550`，密码框**粘贴 token**（不是 GitHub 登录密码）。

### push 报 timeout / Could not resolve host
代理没开或端口不对。确认代理软件在运行，检查：
```bash
git config --global --get http.proxy
curl -sS -o /dev/null -w "%{http_code}" https://github.com
```

### 两边同时改导致冲突
先 `git pull`，手动解决冲突文件，再 `git add -A && git commit && git push`。
自动同步脚本遇到 push 失败会重试并写日志，不会丢本地修改。

### 自动同步会不会把写一半的代码提交上去
不会立刻。脚本要求文件“静默”15 秒才提交。若你正长时间编辑单个文件，
可先关掉自动同步窗口，改完再双击 `sync_push.bat`。

### 我改的是 WorkBuddy 生成的文件，也会同步吗
会。只要文件在项目目录内且不在 `.gitignore` 里。文档（`docs/`、`PROGRESS.md`）
和源码都会同步，回家后可让 WorkBuddy 读 `PROGRESS.md` 快速恢复进度。

---

## 五、当前仓库状态（已就绪的部分）

- 本地 Git 仓库已初始化，分支 `main`，已推送到 GitHub（`origin/main`）。
- `.gitignore` 已排除 `.venv/`、`output/`、`assets/`、模型缓存和 `.env`。
- 代理与凭证助手已配置（`127.0.0.1:7890` + `credential.helper manager`）。
- 同步脚本 `sync_push.bat`、`auto_sync.py`、`run_auto_sync.bat` 已就位。
- 已完成首次推送：`git push -u origin main` 成功，`origin/main` 与本地一致。
- 现在只需双击 `run_auto_sync.bat` 即可开始自动同步。

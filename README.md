# Linux 文件助手

一个 Windows 小工具：双击 exe，填服务器地址 / 用户名 / 密码，连上 Linux 服务器就能**看目录、建文件夹、建空文件、删文件**。

只走 SFTP（SSH 通道），全程加密；**只列出目录内容，不打开、不下载文件内容**。

---

## 1. 怎么用

1. 把 `Linux文件助手.exe` 和 `config.ini` 放在**同一个文件夹**里（放哪都行，U 盘也行）。
2. 双击 `Linux文件助手.exe`。
3. 在顶部填上：
   - **服务器地址**：IP 或域名，例如 `192.168.1.100`
   - **端口**：一般 `22`
   - **用户名**：例如 `root`
   - **密码**
4. 点 **连  接**，中间的列表就会显示服务器上的文件和文件夹。
5. 想记住这些参数，点一下 **保存配置**，下次打开自动带出来。

> 第一次启动如果 Windows 提示“已保护你的电脑”，点「更多信息 → 仍要运行」即可（exe 没有做数字签名，属于正常现象）。

## 2. 界面操作

| 操作 | 怎么做 |
| --- | --- |
| 查看某个文件夹里有什么 | **双击**文件夹，或用 `当前路径` 框直接输入路径后回车 |
| 回到上一级 | 点 `上一级`；或**双击列表第一行的 `..`**（根目录不显示 `..`） |
| 刷新列表 | 点 `刷新`（或按 F5） |
| 新建文件夹 | 点 `新建文件夹`，输入名字（建在当前目录下） |
| 新建空文件 | 点 `新建空文件`，输入名字（建成 0 字节空文件） |
| **批量上传** | **把本地文件/文件夹直接拖进列表区域**，松开即上传到当前目录（见下方专节） |
| 上传文件（按钮） | 点 `上传文件`，可一次选多个文件 |
| 上传文件夹（按钮） | 点 `上传文件夹`，选整个文件夹（保留内部结构递归上传） |
| 删除 | 选中一项，点 `删除选中项`（或按 Delete / 右键菜单） |
| 右键菜单 | 在列表上右键：新建文件夹、新建空文件、上传文件、删除、刷新 |

列表里显示五列：

| 列 | 说明 |
| --- | --- |
| 图标 + 名称 | 文件夹是黄色文件夹图标（名字加粗），文件是纸张图标，符号链接是蓝色图标；文件夹排在文件前面 |
| 类型 | 文件夹 / 文件 / 符号链接 |
| 大小 | 文件显示实际大小（B / KB / MB 自动换算），文件夹显示 `-` |
| 更新时间 | **创建时间和修改时间里较新的那个**（本地时区显示），见下方说明 |
| 属性 | `drwxr-xr-x` 这种 10 位权限串：首位是类型（d=文件夹，-=文件，l=链接），后 9 位是读/写/执行权限 |

> **关于“更新时间”**：这一列取“创建时间”和“修改时间”中较新的一个来显示。通常它就是文件的修改时间；只有当服务器额外提供了创建时间、且创建时间更晚时，才显示创建时间。
>
> Linux / SFTP 协议本身不返回创建时间。程序会依次尝试：① 读取服务器扩展属性；② 用一条 `stat` 命令补全。如果服务器不支持或文件系统没记录，就只按修改时间显示。修改时间是标准字段，正常都会显示。

## 2.5 批量拖拽上传

连上服务器、**进入你想存放的目标目录**后，直接从 Windows 资源管理器里把文件或文件夹拖进中间的列表区域，松开鼠标就开始上传：

- **多选文件**一起拖进去，会全部上传到当前目录。
- **拖一个文件夹**进去，会在当前目录下建一个同名文件夹，并把它里面的所有文件和子目录**按原结构递归上传**。
- 路径里有空格也没问题（已处理）。
- 上传时会弹出一个**进度窗口**：显示“第几个/共几个文件”、总进度条与百分比、当前正在传的文件名，以及该文件的传输百分比；上传期间窗口模态显示，传完自动关闭。
- 传完自动刷新列表，底部提示上传了多少个文件、新建了多少目录。

**同名文件怎么处理？** 如果服务器上已有同名文件，会弹窗让你选：

- **是** → 覆盖全部
- **否** → 跳过所有同名文件
- **取消** → 这次不上传

不想每次都问？可以在源码 `sftp_manager.py` 里把 `var_dnd_conflict` 的默认值从 `"ask"` 改成 `"overwrite"`（总是覆盖）或 `"skip"`（总是跳过）。

> 不方便拖拽时，也可以用底部的 `上传文件` / `上传文件夹` 按钮，效果一样。

> 拖拽功能依赖 `tkinterdnd2`。已随 exe 一起打包，无需额外安装；自己用源码运行时需先 `pip install -r requirements.txt`。

删除是**真的删除，不进回收站**，所以会先弹确认框；文件夹如果里面有内容，会先告诉你有几个文件、几个子文件夹，确认后连同内容一起删。

## 3. 配置文件 config.ini

程序启动时自动读同目录下的 `config.ini`，也可以完全在界面上填写并点“保存配置”让它自己写。

```ini
[server]
host = 192.168.1.100
port = 22
username = root
password = 你的密码
save_password = yes
start_path = /home
```

| 字段 | 说明 |
| --- | --- |
| `host` | 服务器 IP 或域名 |
| `port` | SSH 端口，默认 22 |
| `username` | 登录用户名 |
| `password` | 登录密码（**明文保存**，不想留就设 `save_password = no`） |
| `save_password` | `yes` / `no`，是否在界面“保存配置”时写入密码 |
| `start_path` | 连上后默认打开的目录；留 `/` 表示进入用户家目录 |

小贴士：
- 密码里有 `%`、`#`、中文、空格都没问题。
- 只用 `config.ini` 时，`port`、`save_password`、`start_path` 可以不写，会用默认值。
- 程序关闭时会记住最后浏览的目录；下次连接成功后自动保存，因此 `start_path` 会跟着你最近浏览的位置更新。
- 配置文件用 UTF-8 保存；旧文件如果是 GBK 编码也能正常读取。

## 4. 常见问题

**连不上 / 认证失败**

- 先确认能 `ssh 用户名@地址 -p 端口` 登录，说明网络和端口没问题。
- `认证失败`：密码错了，或者服务器关了密码登录（有些云主机默认只允许密钥登录，需要先在服务器上打开 `PasswordAuthentication yes`，或者改用密钥登录）。
- `连接超时`：地址/端口不对，或者云服务器安全组没放行该端口。
- 提示 `Permission denied`：当前账号对那个目录没有写/删权限（比如普通用户动 `/root`），换有权限的账号或目录。

**关于文件名**

服务器文件名按 UTF-8 解析；如果服务器上是 GBK 等旧编码的文件名，可能显示不出来，会给出提示，不影响其他目录。

**安全提醒**

- 配置文件里的密码是明文。公用电脑上建议取消勾选“保存密码到配置文件”。
- 程序首次连接会自动接受服务器的主机密钥（内网常用做法）。如果公网使用，建议先核对服务器指纹。

## 5. 用 PyCharm 打开、运行、自己打包

工程文件已经配好了，`.venv` 虚拟环境也装好了依赖，直接开箱即用。

**第一步：打开项目**

1. PyCharm → `File` → `Open`，选中 `windows_transfer_linux` 这个文件夹。
2. 设置解释器：`File` → `Settings` → `Project: xxx` → `Python Interpreter` → 点齿轮 `Add Interpreter` → `Add Local Interpreter` → 选 `Existing`，路径指向本目录下的 `.venv\Scripts\python.exe`（PyCharm 通常会自己检测到并提示）。
3. 装依赖（如果 2 里选的 `.venv`，这步一般已经装好，可跳过）：打开底部 `Terminal`，运行：
   ```bash
   .venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

**第二步：直接运行**

右键 `sftp_manager.py` → `Run 'sftp_manager'`，程序窗口就出来了。

> 注意：程序读的配置是**项目根目录下的 `config.ini`**。仓库里给的是 `config.example.ini` 模板，把复制出来的 `config.ini` 填好放根目录即可（它被 `.gitignore` 忽略，不会误传密码）。

**第三步：自己打包 exe**

最简单——**双击 `一键打包.bat`**，它会自动建环境、装依赖、按 `build.spec` 打包，打完会把成品**复制到 bat 同级目录**。所以打包结束后有两个可用的 exe：根目录的 `Linux文件助手.exe` 和 `dist\Linux文件助手.exe`（内容完全一样）。

> 小提醒：`一键打包.bat` 是 **GBK 编码 + CRLF 换行**（Windows 批处理的原生格式，否则中文会乱码、脚本会解析错乱）。用记事本改没问题，但**别用 PyCharm / VSCode 改完存成 UTF-8 + LF**，那样会弄坏它；真要改，记得存回 GBK + CRLF。

或者在 PyCharm 底部 `Terminal` 里手动执行：

```bash
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean build.spec
```

打包参数都写在 `build.spec` 里了（单文件、无控制台、带图标、排除用不到的大库），不用每次手敲一长串命令。想改 exe 名字、图标或加模块，改 `build.spec` 即可。

**工程文件一览**

| 文件 | 作用 |
| --- | --- |
| `requirements.txt` | pip 依赖清单（paramiko + tkinterdnd2） |
| `pyproject.toml` | 标准项目配置，PyCharm / pip 都能识别 |
| `build.spec` | PyInstaller 打包配置 |
| `一键打包.bat` | 双击打包的批处理脚本 |
| `.venv/` | 虚拟环境（已装好依赖，PyCharm 直接选它） |
| `.gitignore` | 忽略 `.venv`、`dist`、`config.ini` 等 |
| `config.example.ini` | 配置模板，复制成 `config.ini` 再填 |

## 6. 源码与二次开发

| 文件 | 作用 |
| --- | --- |
| `sftp_manager.py` | 图形界面（tkinter + tkinterdnd2 拖拽），入口文件 |
| `remote_fs.py` | SFTP 操作封装（连接、列目录、新建、删除、批量上传），与界面解耦 |
| `config.ini` | 配置文件（从 `config.example.ini` 复制而来） |
| `icon.ico` | 程序图标 |

运行源码需要 Python 3.8+ 和依赖：

```bash
pip install paramiko
python sftp_manager.py
```

自己改完重新打包成 exe：

重新打包 exe 有三种方式（推荐第一种）：

```bash
# 方式一：用 build.spec（推荐，参数都在 spec 里）
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean build.spec

# 方式二：命令行一把梭（等效）
.venv\Scripts\python.exe -m PyInstaller --noconfirm --onefile --windowed --name "Linux文件助手" --icon icon.ico sftp_manager.py

# 方式三：直接双击 一键打包.bat
```

产物在 `dist/Linux文件助手.exe`。

想加“下载 / 重命名 / 查看文件内容”，在 `remote_fs.py` 里加方法（`sftp.get` / `sftp.rename`），界面里接个按钮就行。上传功能已经实现（`upload_file` / `upload_tree`），可作为参考。

内容由AI生成

---
AIGC:
  Label: "1"
  ContentProducer: 001191340100MA8QP9WJ5400000
  ProduceID: 986f2abf-ad45-4d90-8234-c64555baf971:534f7377-8e3a-4986-a3ed-ce4fc564c07a
  ReservedCode1: ""
  ContentPropagator: 001191340100MA8QP9WJ5400000
  PropagateID: 986f2abf-ad45-4d90-8234-c64555baf971:534f7377-8e3a-4986-a3ed-ce4fc564c07a
  ReservedCode2: ""
---

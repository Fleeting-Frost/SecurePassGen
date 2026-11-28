# 🔐 SecurePassGen v3.2 — 安全密码生成与管理套件

面向 Windows 的现代化本地加密密码生成与管理桌面应用。采用轻量级半透明悬浮玻璃卡片与可自定义背景壁纸（默认推荐：遮罩浓度 12% · 卡片不透明度 85% · 模糊度 3），支持页面淡出/淡入过渡与防闪烁主题切换、全库 **Scrypt + AES-256-GCM** 认证加密、**密码框自动禁用中文输入法**、**双备用恢复方案（文件哈希密钥 + 6 组 12 位防截屏手写恢复码）**、**WebDAV 仅密文同步**、系统托盘常驻与 `Alt+S` 全局唤出/隐藏快捷键。

---

## 👨‍💻 开发者与开源声明

- **开发者**：FleetingFrost
- **GitHub**：https://github.com/Fleeting-Frost
- **官方网站**：www.lgdfort.com

> 本代码完全开源且免费，我们确保安全和合规以及注重隐私。你的 Star 支持是我们产出的最大动力！

### ⚠️ 下载来源安全提醒
请注意你下载本软件的位置：**本软件不建议在非 GitHub 位置下载，除非其为我们的授权发布站点：**
- **授权站点**：`bbs.lgdfort.com`
- **授权账号**：`Fading Firework`（`UID=1`）

请务必辨别下载来源可信，谨防第三方二次打包与恶意篡改。

---

## 🚀 运行与打包

### 1. 直接运行独立 EXE
```
dist\SecurePassGen.exe
```
双击即可运行，支持单实例唤醒与 `--minimized` 静默启动至系统托盘。

### 2. 源码运行
```bash
pip install -r requirements.txt
python main.py
```

### 3. 打包为 EXE
```bash
python create_icon.py
pyinstaller --clean --noconfirm SecurePassGen.spec
```
产物位于 `dist\SecurePassGen.exe`。

### 4. 运行后端单元测试
```bash
python -m unittest discover -s tests -v
```

---

## 🧩 核心特性与架构

- `spg/core/`：纯 Python 后端（零 UI 依赖）
  - `crypto.py`：Scrypt (`N=2¹⁷, r=8, p=1`) 密钥派生 + AES-256-GCM AEAD 加解密
  - `vault.py`：v4 DEK/KEK 密钥槽封装密文库 (`vault.spv`，向下兼容 v3 与 v2)、删除墓碑同步、历史密码保留、Chrome CSV / JSON / 加密备份导入导出、健康体检
  - `recovery.py`：文件 SHA-256 哈希密钥提取与 6 组 12 位一次性手写恢复码
  - `lockout.py`：持久化渐进式锁屏冷却机制（第 5/6 次 10s、7 次 30s、8 次 45s、9 次 60s、10 次 5 分钟，之后每次递增 `5+2n` 分钟），重启不重置
  - `obfuscate.py`：锁屏输入长度混淆缓冲（前 5 位正常显示，5 位以上概率递增占位符，删除精确还原）
  - `webdav.py`：基于 WebDAV 协议的云同步客户端，强制拦截一切非 `.spv` 密文上传
  - `generator.py` & `strength.py` & `sshkeys.py`：CSPRNG 随机密码、易记音节口令、PIN、轨迹熵池、OpenSSH 密钥对生成
- `spg/platform/`：Windows 系统集成层
  - `win32.py`：密码输入自动禁用中文输入法 (`imm32`)、`WDA_EXCLUDEFROMCAPTURE` 防截屏/防录屏、DWM 半透明玻璃与防闪烁重绘控制、Windows DPAPI 本地加密凭据、全局热键 `Alt+S`、单实例互斥唤醒、Win+V 剪贴板隔离
  - `tray.py`：基于 `pystray` 的多状态系统托盘图标与快捷菜单
- `spg/ui/`：不对称悬浮标题卡片 + 半透明玻璃页面 + 自定义壁纸系统 + 淡入淡出转场动画
  - `密码生成器` / `轨迹熵生成` / `SSH 密钥` / `密码库` / `安全中心` / `备份同步` / `设置` / `关于`

---

## ⌨️ 快捷键

| 快捷键 / 操作 | 功能 |
|------|---------|
| **`Alt + S`**（全局，可在设置页自定义录制） | 窗口隐藏或位于后台时唤出置顶；位于前台时隐藏回系统托盘 |
| **`Ctrl + L`** | 立即锁定密码库并清空内存密钥与剪贴板 |
| **`Ctrl + 1 ~ 8`** | 快速切换 8 个功能页面 |
| **`Ctrl + G` / `Ctrl + Shift + C`** | 在密码生成器页快速重新生成 / 复制密码 |
| **`Ctrl + F` / `Ctrl + N`** | 在密码库页快速聚焦搜索框 / 新建密码 |

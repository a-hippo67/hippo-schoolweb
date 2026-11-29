# schoolweb v1.0 —— 大屏门禁（静态密码 + IP 白名单）

**v1.0 定位**：纯密码系统，无 manager 在线依赖。大屏各自持本地密码池（sha256 哈希集合），
客户端凭密码获取 12 小时白名单，靠 10 秒心跳续期；管理员改密须逐台推送（替换语义）。

三个角色：

| 角色 | 形态 | 文件 |
|---|---|---|
| 大屏端 | Win7 + Python 3.8（纯标准库） | `daping/daping_server.py` |
| manager | Python 脚本（下载占位 + 批量推密） | `manager/manager.py`、`manager/push_passwords.py` |
| 客户端 | Windows exe/msi + 安卓 APK | `release/` 下三个安装包 |

## 一、大屏端（每台大屏都跑一份）

要求 Python ≥ 3.7（Win7 机器用自带 3.8.9 实测通过）：

```bat
cd daping
D:\...\python38\python.exe daping_server.py          # 默认端口 8059
D:\...\python38\python.exe daping_server.py 8060     # 指定端口
```

- 首次运行在同目录生成 `config.json`：`port / admin_password（默认 admin123，务必改）/ ttl_hours=12 / clean_interval=60`。
- 密码池持久化在 `passwords.json`（存哈希，不存明文）。
- 接口：
  - `POST /auth {"password": "..."}` → 200 放行该 IP 入白名单；401 密码错误/池为空
  - `POST /heartbeat` → 白名单未过期才 200，并把过期时间重置为 now+12h；403 需重新 auth
  - `GET /count` → 白名单内未过期 IP 数（客户端选最少）
  - `POST /admin_set_password {"admin_password": "...", "passwords": ["p1","p2"]}` → **替换**整个密码池
- 后台线程每 60 秒清理过期 IP。

**防火墙**：首次运行需放行该端口入站。

## 二、manager（管理员的机器）

```bat
cd manager
python manager.py            # 0.0.0.0:8060，浏览器打开 http://本机:8060 看下载页
```

把客户端安装包（exe/msi/apk）放进 `manager/download/`，下载页自动列出。

批量改密（v1.0 唯一改密方式，逐台推送、替换池）：

```bat
python push_passwords.py screens.txt admin123 新密码1 新密码2
```

`screens.txt` 每行 `ip:port`（# 注释）。脚本逐台调 `admin_set_password`，输出每台 OK/FAIL。

## 三、客户端

- **Windows exe（直接使用）**：`schoolweb-client-1.0.exe` 双击即用，免安装。
- **Windows MSI（下载分发）**：`schoolweb-client-1.0.msi`，双击安装，开始菜单有快捷方式。
- **安卓 APK**：`schoolweb-client-1.0.apk`（minSdk 21，Android 5.0+；已 debug 签名 v1+v2+v3，
  未上架应用市场，直接安装）。

用法：填大屏地址（逗号/换行分隔多个 ip:port）→ 填密码 → 连接。
客户端会拉各台 `/count` 自动挑在线设备最少的一台认证，之后每 10 秒心跳续期；
心跳连续失败 3 次自动换目标重连。偏好（地址列表）自动记忆。

**关窗不退出**：点 X 会缩到系统托盘，托盘左键单击/菜单"显示窗口"恢复，菜单"退出"才真正退出。

## 协议一览（大屏端口，默认 8059）

| 方法 | 路径 | 请求 | 成功响应 | 失败 |
|---|---|---|---|---|
| POST | /auth | `{"password":"..."}` | `{"ok":true,"expires_at":ts}` | 401 |
| POST | /heartbeat | `{}` | `{"ok":true,"expires_at":ts}` | 403 |
| GET | /count | - | `{"count":N}` | - |
| POST | /admin_set_password | `{"admin_password":"..","passwords":[..]}` | `{"ok":true}` | 403 |

## 测试与构建证据

- `tests/test_v1_server.py`（14 项）：用 Win7 的 Python 3.8.9 起真实服务，覆盖空池拒绝、
  管理员改密（替换语义 + passwords.json 落盘）、auth/心跳/过期清理。
- `tests/test_manager.py`（8 项）：manager 下载页字节一致、push_passwords 真推一台大屏
  并验证新密码可用旧密码被拒。
- `tests/test_client.py`（12 项）：count 择优、裸地址补协议、自动重连、心跳、GUI 真开窗、
  托盘真创建、关窗隐藏/单击恢复（真消息投递验证）。
- MSI 用 msiexec /a 解包验证内容完整；exe/解包 exe 均冒烟启动正常。
- APK 构建链：javac(--release 8, android-all 9) → D8(classes2.dex) → apktool 3.0.3 b
  (manifest+图标) → uber-apk-signer 签名（v1/v2/v3 verified, zipalign ok）。

## v1.1+ 待办（见 spec）

- v1.1：本地校验失败回源 manager 核对（懒同步）
- v1.2 / v2.2：manager 广播通知 + 大屏主动拉取 + ack
- v2.x：用户名体系、每用户 2 台设备限额

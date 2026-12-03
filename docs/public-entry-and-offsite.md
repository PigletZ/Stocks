# HTTPS 入口和异地备份

生产环境由 Caddy 在 80、443 端口接入，应用监听本机 18000。旧入口 8000 跳转至固定 HTTPS 地址。应用只信任来自本机代理的转发地址。服务健康可从本机通过 `http://127.0.0.1:18000/api/health` 检查。

部署文件在 `deploy/`。Caddy 使用 `/etc/stocks-edge/edge.env` 中的 `STOCKS_PUBLIC_HOST`，默认向 Let's Encrypt 申请短期证书并托管续期。公网 IP 证书需要 80 或 443 对验证服务可达。安装后先用正常证书验证检查公网入口，再将应用改为仅监听本机。域名接入可设置 `STOCKS_ACME_PROFILE=tlsserver`。证书由 systemd 服务保存在 `/var/lib/stocks-edge`。

登录、访客签发、财务对比分别按来源地址在滚动一分钟内限制 8、15、8 次。单进程同时处理至多一项管理员财务对比、两项访客财务对比，过限返回 429 和 Retry-After。当前部署使用一个应用进程。

异地任务需要独立的 S3 或 SFTP 目标和接收方 GPG 公钥。将完整公钥指纹填入 `STOCKS_OFFSITE_RECIPIENT`，将配置好的 rclone 远端目录填入 `STOCKS_OFFSITE_REMOTE`。两项存放在服务器的 `/etc/kimi/stocks/offsite.env`。rclone 凭据放在仅运行账号可读的配置文件，必要时在同一环境文件指定 `RCLONE_CONFIG`。SFTP 使用预先验证的主机公钥。生产机导入公钥，解密私钥单独保管。

手动运行 `backend/scripts/backup_offsite.py` 验证上传后启用 `deploy/stocks-offsite.timer`，每日北京时间 04:00 执行。任务先核对最近本机副本，再加密上传，回读核对密文 SHA-256。保留期限在独立存储侧设置。单独保存输出的对象名、密文和原件 SHA-256，以便主机丢失时独立恢复。

在独立恢复机配置相同远端并导入解密私钥，执行 `backup_offsite.py --verify --object <文件名> --sha256 <密文哈希> --source-sha256 <原件哈希>`。脚本下载至私有临时目录，验证两份摘要并检查 SQLite 一致性。上传记录仍可用时，可仅传 `--verify` 并核对结构和各表行数。

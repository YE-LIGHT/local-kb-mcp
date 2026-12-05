# 备份与恢复

备份文件按 mtime 倒排，最新在前。
备份使用 gzip 压缩，每份约 371MB。
doctor 会检查 backup 目录和 mirror。

恢复命令：python kb.py restore backup/kb-xxx.db.gz

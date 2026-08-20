# 存档副本 —— 服务器上实际使用的是 /home/ubuntu/ah-ah-korean/gunicorn.conf.py
# 那一份未纳入 git，内容与本文件一致。在服务器上改了配置，记得同步回这里。
# 部署说明见 DEPLOY.md

import multiprocessing

bind = "unix:/home/ubuntu/ah-ah-korean/gunicorn.sock"
workers = 2
worker_class = "sync"
threads = 1
timeout = 120
accesslog = "/home/ubuntu/ah-ah-korean/logs/gunicorn_access.log"
errorlog = "/home/ubuntu/ah-ah-korean/logs/gunicorn_error.log"
loglevel = "info"
proc_name = "ahah"

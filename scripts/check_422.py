import os
import paramiko

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect('169.58.230.132', username='root', password=os.environ.get("VPS_ROOT_PASS", ""))

cmd = """curl -s 'http://127.0.0.1:8080/api/analytics?filter=CAP-SPX-006'"""
stdin, stdout, stderr = ssh.exec_command(cmd)
print(stdout.read().decode('utf-8'))
ssh.close()

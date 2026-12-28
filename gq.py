"""中国区 Garmin Connect 登录。密码只在交互式首次登录时输入。"""
from pathlib import Path
from getpass import getpass

STORE = Path.home()/'.garmin-xunji'/'cn'


def connect():
    from garminconnect import Garmin
    if not STORE.exists():
        raise RuntimeError('请先运行 python gq.py')
    client = Garmin(is_cn=True)
    client.login(str(STORE))
    return client


def login():
    from garminconnect import Garmin
    STORE.mkdir(mode=0o700, parents=True, exist_ok=True)
    client = Garmin(input('Garmin 中国区邮箱：').strip(), getpass('密码：'),
                    is_cn=True, prompt_mfa=lambda: getpass('验证码：'))
    client.login(str(STORE))
    print('登录成功。令牌保存在本机用户目录。')


if __name__ == '__main__':
    try:
        login()
    except Exception as error:
        raise SystemExit('登录未完成，请检查账号地区、网络或验证方式。' + type(error).__name__)

"""Create the first operator account interactively after running database migrations."""
from getpass import getpass

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.db import SessionLocal
from app.models import AdminAccount
from app.security import passwords


def main():
    username = input('后台管理员用户名：').strip()
    if not 3 <= len(username) <= 64:
        raise SystemExit('用户名长度须为 3 至 64 个字符。')
    password = getpass('后台管理员密码（至少 12 位）：')
    if len(password) < 12 or len(password) > 64 or password != getpass('再次输入密码：'):
        raise SystemExit('密码不符合长度要求或两次输入不一致。')
    with SessionLocal() as db:
        if db.scalar(select(func.count()).select_from(AdminAccount)):
            raise SystemExit('已有后台账号，不能重复执行初始化。')
        db.add(AdminAccount(id='ADM-bootstrap', username=username, password_hash=passwords.hash(password),
                            nickname=username, role='ADMIN', enabled=True, session_epoch=0))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise SystemExit('初始化冲突，请核对后台账号。') from None
    print('初始后台账号已创建。可使用该账号登录本机运营后台。')


if __name__ == '__main__':
    main()

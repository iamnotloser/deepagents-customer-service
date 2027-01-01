"""The repository ignores local credentials while keeping public example configs."""
from pathlib import Path
import subprocess


def test_environment_files_are_ignored_but_examples_are_shareable(tmp_path):
    root = Path(__file__).resolve().parents[2]
    (tmp_path / '.gitignore').write_bytes((root / '.gitignore').read_bytes())
    subprocess.run(['git', 'init', '--quiet', str(tmp_path)], check=True, capture_output=True)
    def ignored(path: str) -> bool:
        result = subprocess.run(['git', '-c', 'core.excludesFile=', 'check-ignore', '--no-index', '-q', path],
                                cwd=tmp_path, capture_output=True)
        assert result.returncode in (0, 1)
        return result.returncode == 0
    for path in ('customer-work-python/.env', 'customer-work-python/.env.local',
                 'customer-work-python/.env.production', 'customer-work-python/.mysql.env',
                 'customer-work-python/.mysql.env.local', 'customer-work-python/frontend/.env.production.local',
                 'customer-work-python/admin-frontend/.env.local'):
        assert ignored(path), path
    for path in ('customer-work-python/.env.example', 'customer-work-python/.env.production.example',
                 'customer-work-python/.mysql.env.example', 'customer-work-python/frontend/.env.development',
                 'customer-work-python/admin-frontend/.env.development'):
        assert not ignored(path), path

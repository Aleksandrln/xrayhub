# Сборка из любого каталога: build/ и dist/ — в корне репозитория.
cd "$(dirname "$0")/.." || exit 1
#pip install -r deploy/requirements-build.txt
pyinstaller --noconfirm deploy/xrayhub.spec

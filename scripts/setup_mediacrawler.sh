#!/usr/bin/env bash
# 一键准备 MediaCrawler 环境（不替你完成扫码登录，需要手动）。
# 用法:
#   bash scripts/setup_mediacrawler.sh [安装目录]
#   PYTHON=python3.12 bash scripts/setup_mediacrawler.sh
#
# MediaCrawler 的 requirements.txt 把 matplotlib/pydantic 等锁在 2024 年的老版本，
# 这些 wheel 不支持 Python 3.13/3.14。脚本会自动挑一个兼容版本（3.12 优先）。
set -euo pipefail

DEST="${1:-$HOME/code/MediaCrawler}"

# ---- 选 Python 解释器 -------------------------------------------------------
pick_python() {
  if [[ -n "${PYTHON:-}" ]]; then
    if command -v "${PYTHON}" >/dev/null 2>&1; then
      echo "${PYTHON}"
      return
    fi
    echo "❌ 指定的 PYTHON=${PYTHON} 不存在" >&2
    exit 1
  fi
  for v in 3.12 3.11 3.10; do
    if command -v "python${v}" >/dev/null 2>&1; then
      echo "python${v}"
      return
    fi
  done
  cat >&2 <<EOF
❌ 没找到 Python 3.10 / 3.11 / 3.12。
   MediaCrawler 锁定了 2024 年的依赖（matplotlib==3.9.0, pydantic==2.5.2 等），
   不能跑在 3.13+ 上。

   推荐安装 3.12：
     brew install python@3.12
   然后重跑：
     PYTHON=python3.12 bash scripts/setup_mediacrawler.sh
EOF
  exit 1
}

PY=$(pick_python)
PY_VERSION=$("${PY}" -c 'import sys;print("%d.%d" % sys.version_info[:2])')
echo "==> 使用 ${PY} (Python ${PY_VERSION}) 建立 MediaCrawler 虚拟环境"

# ---- 克隆/更新仓库 ---------------------------------------------------------
if [[ -d "${DEST}/.git" ]]; then
  echo "==> 已存在仓库 ${DEST}，执行 git pull"
  git -C "${DEST}" pull --ff-only
else
  echo "==> 克隆 MediaCrawler 到 ${DEST}"
  git clone https://github.com/NanmiCoder/MediaCrawler "${DEST}"
fi

cd "${DEST}"

# ---- 校验/重建 .venv -------------------------------------------------------
need_rebuild=0
if [[ -d ".venv" ]]; then
  EXISTING=$(./.venv/bin/python -c 'import sys;print("%d.%d" % sys.version_info[:2])' 2>/dev/null || echo "0.0")
  if [[ "${EXISTING}" != "${PY_VERSION}" ]]; then
    echo "==> 现有 .venv 是 Python ${EXISTING}，与目标 ${PY_VERSION} 不一致，重建"
    need_rebuild=1
  fi
fi
if [[ ! -d ".venv" || "${need_rebuild}" == "1" ]]; then
  rm -rf .venv
  echo "==> 创建独立虚拟环境 .venv（${PY} → Python ${PY_VERSION}）"
  "${PY}" -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate

# ---- 安装依赖 --------------------------------------------------------------
echo "==> 升级 pip / wheel / setuptools"
pip install --upgrade pip wheel setuptools >/dev/null

echo "==> 安装 MediaCrawler 依赖（首次较慢，约 2-5 分钟）"
pip install -r requirements.txt

echo "==> 安装 Playwright Chromium"
playwright install chromium

cat <<EOF

==========================================================
✔ MediaCrawler 准备完成
   路径:   ${DEST}
   Python: ${PY_VERSION}

下一步：
1. 把以下路径写入 hot-comments 的 config.yaml：
     mediacrawler:
       enabled: true
       repo_path: "${DEST}"
       python: "${DEST}/.venv/bin/python"
2. 第一次跑某个平台时，请保持 headless: false 完成扫码登录。
   登录态会被 MediaCrawler 缓存，后续可以切回 headless: true。
==========================================================
EOF

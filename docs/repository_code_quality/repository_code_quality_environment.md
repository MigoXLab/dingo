# 仓库代码质检环境部署

本文对应 Dingo 的 `RuleRepositoryCodeValidator` / `LLMRepositoryCodeQualityPipeline`（V1）/ `LLMRepositoryCodeQualityPipelineV3`（主质检），当前示例使用单机 `LocalExecutor`。评估流程与配置见 [仓库代码质检](repository_code_quality.md)；这里仅说明运行主机要准备的依赖及验收方法。

## Python 主环境

在 Dingo 源码目录安装仓库代码质检扩展：

```bash
python3 -m pip install -e '.[repository]'
```

`[repository]` 安装 `requirements/repository.txt` 中的 Tree-sitter、Pygments、YARA Python 绑定等依赖。仅安装该 requirements 文件不会安装 Dingo 自身。Python 要求 3.10 或更新版本；若从源码构建 `yara-python`，可能还需要系统 `libyara` 和编译工具。`tree-sitter-language-pack` 要求 1.13 或更新版本：0.9.x 缺 blade/gherkin/gradle/lean/less/pug/razor/vb 八个文法，会让语法检查静默降级，质检启动时的环境探测（fail-fast）将直接报错拒绝运行。

## 系统扫描器与病毒库

ClamAV 和 Gitleaks 是独立的系统命令，pip 依赖无法提供。请用当前主机支持的包管理器或经批准的离线包安装，并确保运行 Dingo 的用户可以执行 `clamscan` 与 `gitleaks`。Gitleaks 需要 8.19 或更新版本：质检代码调用 `gitleaks dir` 子命令，该子命令自 8.19 引入，发行版仓库中的旧 8.x 只支持 `detect` 语法，无法使用，因此 Linux 上建议从 GitHub Releases 安装官方二进制。ClamAV 还需要可读取的病毒库，扫描时使用 `--fail-if-cvd-older-than=30` 拒绝超过 30 天的病毒库。

Ubuntu / Debian：

```bash
sudo apt update && sudo apt install -y clamav
sudo systemctl enable --now clamav-freshclam   # 病毒库自动更新服务
# Gitleaks 不用 apt 版本（多为旧 8.x），从 GitHub Releases 安装：
GITLEAKS_VERSION=8.24.3
curl -LO "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz"
sudo tar -xf "gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz" -C /usr/local/bin gitleaks
sudo chmod +x /usr/local/bin/gitleaks
```

CentOS / RHEL / Rocky（ClamAV 走 EPEL，Gitleaks 同上从 GitHub Releases 安装）：

```bash
sudo dnf install -y epel-release
sudo dnf install -y clamav clamav-update
sudo systemctl enable --now clamav-freshclam
```

macOS（Homebrew）：

```bash
brew install clamav gitleaks
# 先按主机环境配置 freshclam 的数据库/镜像设置，再更新病毒库：
freshclam
```

病毒库必须保持在 30 天内。启用 `clamav-freshclam` 服务即定期自动更新（用 `systemctl status clamav-freshclam` 确认在跑）；手动补一次用 `sudo freshclam`。离线或隔离主机可通过内部镜像分发 gitleaks 二进制和 CVD 文件（`main.cvd`、`daily.cvd`、`bytecode.cvd`，来源 database.clamav.net）放入 ClamAV 数据库目录，但必须同时提供 30 天内可刷新的机制，否则 ClamAV 通道会因病毒库过期失效。

先检查命令，再执行与质检代码相同的实际扫描预检：

```bash
command -v clamscan
command -v gitleaks
gitleaks version   # 应 >= 8.19
python3 - <<'PY'
from dingo.model.rule.repository_code_quality.rules.clamav_scan import ClamAVBatchScanner
from dingo.model.rule.repository_code_quality.rules.gitleaks_scan import GitleaksBatchScanner
print('clamav:', ClamAVBatchScanner().capability())
print('gitleaks:', GitleaksBatchScanner().capability())
PY
```

两项结果都应为 `status: available`。完整管线默认开启 `clamav_enabled` 和 `gitleaks_enabled`，由 `repository_local` / `repository_s3` 业务数据集按 `executor.batch_size` 批量扫描，规则适配器读取结果；单独使用规则评估器时默认关闭。启用但不可用的扫描器（命令缺失、capability 预检失败、Gitleaks 版本低于 8.19、病毒库超过 30 天）会在启动时直接报错，不会带病运行——安装好系统命令或显式关闭对应开关。命令安装在非 `PATH` 位置时，可通过评估器配置中的 `clamav_executable` / `gitleaks_executable` 指定路径。运行中单个批次的扫描错误仍保留未评估标签，不能视作扫描干净。

## 可选语法仲裁器

真实语言解析器按运行主机上可用的命令自动探测：Swift 对应 `swift`，C/C++/Objective-C 对应 `clang`，Fortran 对应 `gfortran`，Verilog 对应 `iverilog`，GLSL 对应 `glslangValidator`。这些命令由相应语言工具链提供，只需为需要复判的语言安装。缺失时相应仲裁通道不可用。

跨版本 Tree-sitter 复判需要独立 Python 环境，不能将旧版 grammar 装进 Dingo 主环境：

```bash
python3 -m venv ~/.dingo/arbiter
~/.dingo/arbiter/bin/python -m pip install -r requirements/repository-arbiter.txt
~/.dingo/arbiter/bin/python -c 'from tree_sitter_language_pack import get_parser; assert not get_parser("python").parse(b"x = 1\n").root_node.has_error'
```

Dingo 会尝试 `DINGO_SYNTAX_PACK2_PYTHON` 指定的解释器、`~/.dingo/arbiter/bin/python`，以及源码目录下的 `.arbiter-venv/bin/python`。这些工具均为可选；缺失时语法交叉复判的覆盖减少，其他质检继续运行。缺失会在启动时以 WARNING 汇总说明降级后果：仲裁 venv 缺失则首判语法错误维持硬失败不复判（失败变多是环境降级所致），真实编译器缺失则对应语言失去双源确认、落单源 review。

## 运行验收

按 [单机入口](repository_code_quality.md#localexecutor-entry-point) 用小批量 JSONL 运行一次；完整管线默认运行 ClamAV 和 Gitleaks，应确认输出中没有 `clamav_scan_error` / `gitleaks_scan_error`，同时检查语法相关覆盖标签。模型复核还需要 `OPENAI_API_KEY`、`OPENAI_BASE_URL`、`OPENAI_MODEL` 环境变量。

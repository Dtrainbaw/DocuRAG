# DocuRAG
面向技术文档的本地证据检索与问答服务。Windows 和 Linux 容器已跑通真实 HTTP 入库、检索、证据返回及删除。默认只运行本地推理，问答返回 evidence_only；连接外部模型需单独启用。Swagger 位于 http://127.0.0.1:8000/docs 。

## 本机启动
在本目录执行下列 PowerShell 命令。本机已准备好虚拟环境和两套经过校验的 ONNX 模型。
```powershell
cd D:\ChatGPT\Coding-Agent-Lab\DocuRAG
.\.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```
新机器使用 Python 3.12。以其实际解释器替换以下第一行的 python。安装依赖后，模型下载器复用已检验文件；本次使用公开镜像完成下载。
```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m evaluation.models --host https://hf-mirror.com
```
模型文件约 321 MB（十进制）。依赖的直接版本在 requirements.txt，本次 Windows 环境全量清单在 runs/windows-packages.txt。模型修订号在 evaluation/models.py，四个文件的 SHA-256 在 data/model-hashes.json。默认状态持久化在 state/live。单个状态目录只可由一个服务进程持有。文件名是文档逻辑标识，改名会新增文档，同名新内容替换旧版本。

## 请求示例
在第二个 PowerShell 窗口进入同一目录。
```powershell
$base='http://127.0.0.1:8000'
curl.exe -s -F "file=@data/documents/statistics.md" "$base/documents"
Invoke-RestMethod "$base/documents"
$q=@{question='median_low 在偶数个数据点时选哪个数？';strategy='rerank';top_k=3;candidates=16} | ConvertTo-Json
Invoke-RestMethod "$base/search" -Method Post -Body ([Text.Encoding]::UTF8.GetBytes($q)) -ContentType 'application/json'
Invoke-RestMethod "$base/query" -Method Post -Body ([Text.Encoding]::UTF8.GetBytes($q)) -ContentType 'application/json'
```
GET /health 返回文档数和已加载模型。DELETE /documents/{document_id} 删除指定文档及索引。其余检索策略值为 dense、sparse 和 hybrid。文件上限 4 MiB，问题上限 800 字符，PDF 仅支持可抽取文本。配置项见 .env.example，通过进程环境变量传入，服务不会自动读取该文件。获得调用授权后才设置 DOCURAG_ENABLE_LLM=1、模型、完整 chat/completions 地址和 API Key。API Key 只作请求头使用。

## 复核
```powershell
New-Item -Force -ItemType Directory state | Out-Null
.\.venv\Scripts\python -m pytest -q --basetemp=state/pytest-local
.\.venv\Scripts\python -m evaluation.run runs/replay-01
```
pytest 专用临时目录由 pytest 管理，请勿放入个人数据。实验输出需使用新目录。实验会验证已冻结的语料和问题哈希，直接读取快照，不需要重新生成标签。数据许可见 data/SOURCES.md。完整对照、逐题记录、模型哈希、实际字符数和候选 ID 位于 runs/frozen-01。六个 API 的本机请求输出和 Trace 位于 runs/local-http.json、runs/local-trace.jsonl。

## Docker
本机已有构建好的 docurag:local。提供的命令使用只读模型挂载和独立数据卷。Dockerfile 以非 root 用户运行。
```powershell
docker build -t docurag:local .
$modelPath=(Resolve-Path models).Path
docker run --rm -p 127.0.0.1:8000:8000 --mount "type=bind,source=$modelPath,target=/srv/models,readonly" --mount "type=volume,source=docurag-data,target=/srv/state" docurag:local
```
本机首次拉取基础镜像时 Docker Hub 认证超时；实际构建使用缓存的 Python 3.12.16。在本机可用 `docker build --build-arg BASE=docurag-base:3.12.16 -t docurag:local .` 复跑。构建日志 runs/docker-local-base.log，容器 HTTP 记录 runs/docker-http.json、runs/docker-server.log、runs/docker-trace.jsonl。对专用空实例执行 `python -m evaluation.smoke http://127.0.0.1:8000 runs/smoke-new.json` 可重放上传、查询和删除。

## 三分钟演示
1. 前 45 秒打开 Swagger，上传 statistics.md 两次，展示 duplicate 和相同版本号。
2. 之后 60 秒使用同一问题切换 sparse 与 rerank，在 /search 查看章节、证据、原始排名。在 /query 通过 request_id 对照 Trace。
3. 接下来 45 秒打开实验逐题结果 q12、q26，对照 top-10 证据和重排耗时。
4. 最后 30 秒展示容器 HTTP 日志、pytest 与付费生成评测的授权边界。

[架构决策](docs/ADR.md)

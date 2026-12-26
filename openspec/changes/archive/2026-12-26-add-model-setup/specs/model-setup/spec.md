# model-setup Specification

## Purpose

让不同显存与网络环境的 Windows 本机用户能在编辑器设置页内选择低显存预设、一键下载模型权重或直接使用自己的本地 `.gguf` 文件，并获得不破坏 ComfyUI 主环境的运行环境配置引导。

## ADDED Requirements

### Requirement: 内置预设模型目录固定且可校验

系统 SHALL 只内置固定 ID 的预设模型条目（本地翻译 1.8B/7B、本地重描述 Q4/Q5、相似度 WeMM），每个下载文件 MUST 指定仓库、固定 commit revision、相对文件名、精确字节数与 64 位 SHA256。下载与连通性探测接口 MUST NOT 接受请求提供的任意 URL、仓库名或目标路径。

#### Scenario: 非法条目被拒绝
- **WHEN** 下载请求传入目录外的 item ID 或附带自定义 URL/路径字段
- **THEN** 返回 400，不发起任何下载请求

### Requirement: 下载支持断点续传与完整性校验

下载 SHALL 先写入 `.part` 临时文件，支持 HTTP `Range` 续传（206 追加、200 重写、416 且大小吻合转校验），完成后核对精确字节数与 SHA256 才原子替换到正式路径；取消或中断 SHALL 保留 `.part` 以便下次续传。下载开始前 SHALL 检查磁盘剩余空间充足；目标已存在但大小不一致且未显式允许覆盖时 MUST 拒绝。

#### Scenario: 哈希不符不落盘
- **WHEN** 下载完成但计算出的 SHA256 与清单不一致
- **THEN** 删除 `.part`，正式路径不出现坏文件，任务状态为 error

#### Scenario: 断点续传
- **WHEN** 上次取消留下部分 `.part` 文件，用户再次开始下载
- **THEN** 带 Range 头从已下载位置继续，校验通过后原子就位

### Requirement: 下载源可切换且状态查询只读

下载源配置 `download_source` 只接受 `huggingface` 或 `hf-mirror`（非法值返回 400 且不半保存其他字段）。源连通性探测仅在用户显式调用时发元数据请求；`GET /api/setup/status` MUST 只读，不访问外网、不加载模型、不探测显存。

#### Scenario: 状态查询零外网
- **WHEN** 请求模型准备状态接口
- **THEN** 不发出任何外部 HTTP 请求，直接返回本地安装与下载进度快照

### Requirement: 相似度权重整套校验与独立环境脚本固定参数

相似度模型的 23 个必需文件 SHALL 全部下载并校验通过后才进入正式模型目录。一键配置相似度独立环境只执行包内固定脚本、不传 `-Recreate`、不接收任何前端路径或额外参数，也不改动 ComfyUI 主 `.venv`。

#### Scenario: 相似度环境参数不可注入
- **WHEN** 调用相似度环境配置接口并附带额外参数字段
- **THEN** 额外字段被忽略，子进程命令行只含解释器与固定脚本绝对路径

### Requirement: 设置页模型准备面板

设置弹窗 SHALL 提供「模型准备」面板，展示预设档位与显存需求、下载/取消进度、已下载模型的「设为当前」操作、自定义 `.gguf` 路径与显存阈值输入、`llama-cpp-python` / 相似度独立环境 / Ollama 的安装引导。磁盘或错误文本渲染 MUST 使用 `textContent`。

#### Scenario: 预设下载后设为当前
- **WHEN** 某翻译预设已安装完成，用户点击「设为当前翻译模型」
- **THEN** 前端提交对应 `localmt_model` 路径到 `/api/config` 保存生效

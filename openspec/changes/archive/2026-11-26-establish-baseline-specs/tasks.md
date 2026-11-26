# Tasks

## 1. 盘点现有行为

- [x] 1.1 从测试断言反推已锁定的外部行为（六套测试 + 前端回归）
- [x] 1.2 核对 `routes.py` 的路由表与各处理函数的实际校验/返回
- [x] 1.3 核对 `history.py` / `translate.py` / `tagdict.py` / `favorites.py` 的常量与语义
- [x] 1.4 核对 `nodes.py` 三个节点的输入输出与批次推进语义

## 2. 划分能力边界

- [x] 2.1 按「一组相关的外部承诺」切分，而非按文件或提交历史切分
- [x] 2.2 把横切不变量（路径安全、凭据外泄）单独成能力
- [x] 2.3 确认每份 spec 不描述尚未实现的行为

## 3. 编写规格

- [x] 3.1 `dataset-browsing`
- [x] 3.2 `caption-editing`
- [x] 3.3 `version-history`
- [x] 3.4 `path-safety`
- [x] 3.5 `baidu-translation`
- [x] 3.6 `tag-dictionary`
- [x] 3.7 `vocabulary-favorites`
- [x] 3.8 `editor-navigation`
- [x] 3.9 `dataset-nodes`

## 4. 验证

- [x] 4.1 `openspec validate establish-baseline-specs` 通过
- [x] 4.2 逐条 requirement 能在现有测试或代码中找到对应依据
- [x] 4.3 无代码改动，六套测试不受影响

# Tasks

## 1. 后端渲染与工作流

- [x] 1.1 新增 `localedit.py`：校验区域、渲染 mask/标记图、组装 prompt、合成结果
- [x] 1.2 新增 `data/workflows/qwen_localedit_9step.api.json`（官方编码 + 三图输入 + 源 latent）
- [x] 1.3 `comfy_client.py`：局部编辑槽位解析、canvas 尺寸计算、三图上传与提交
- [x] 1.4 `BUILTIN_WORKFLOWS` 增加 `localedit`

## 2. 接口

- [x] 2.1 `/api/wash/run` 在 `workflow=localedit` 时校验 `regions` 并走局部编辑分支
- [x] 2.2 渲染失败返回 400 且给出具体区域/字段
- [x] 2.3 复用既有锁、队列检查、显存释放、staging、apply/discard
- [x] 2.4 临时标记图/mask 在请求结束时清理

## 3. 前端

- [x] 3.1 新增专用局部编辑弹窗：画布、画笔/矩形、撤销/清空
- [x] 3.2 多区域颜色与每区指令；最多 4 个；删除区域
- [x] 3.3 选中「局部编辑」时 `washCurrent` 打开绘制弹窗而不是直接推理
- [x] 3.4 生成后复用既有预览弹窗（替换原图/放弃）
- [x] 3.5 颜色按图片最少出现的 4 个候选分配

## 4. 测试

- [x] 4.1 渲染：mask 覆盖正确、标记图带彩色线、prompt 含每区指令
- [x] 4.2 校验：无区域、空指令、非法颜色、坐标异常
- [x] 4.3 合成：区域外像素与原图一致
- [x] 4.4 客户端：局部编辑模板槽位、三图注入、canvas 尺寸
- [x] 4.5 前端：弹窗结构、区域增删、生成请求携带 regions
- [x] 4.6 既有去水印/换白底/自定义测试保持全绿

## 5. 文档与验证

- [x] 5.1 README 增加「局部编辑」用法与区域外保留说明
- [x] 5.2 AGENTS 记录位置提示 vs 硬边界的区别、源 latent 与合成语义
- [x] 5.3 node --check + 全部测试
- [ ] 5.4 重启 ComfyUI 后真机跑一次双区域编辑
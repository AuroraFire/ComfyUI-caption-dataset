# editor-layout Specification

## Purpose

定义字幕编辑器多栏布局与可拖拽分隔条的尺寸约束、持久化与交互行为，使三栏宽度在不同屏幕与窗口尺寸下保持可用且调整结果可记忆。

## Requirements

### Requirement: 宽屏三栏可分别调整宽度

在宽度不小于 992px 时，编辑器 SHALL 以「文件列表 | 分隔条 | 图片栏 | 分隔条 | 编辑栏」五列布局展示，两条分隔条 SHALL 可拖拽。拖动左分隔条 SHALL 改变文件列表宽度并保持图片栏宽度不变；拖动右分隔条 SHALL 改变图片栏宽度并保持文件列表宽度不变；编辑栏 SHALL 吃掉剩余空间。

每条分隔条 SHALL 有可见的抓握提示与 `col-resize` 光标，MUST NOT 在拖动期间选中页面文字。

#### Scenario: 拖宽文件列表
- **WHEN** 用户向右拖动文件列表与图片栏之间的分隔条
- **THEN** 文件列表变宽，编辑栏相应变窄，图片栏宽度不变

#### Scenario: 缩窄图片栏
- **WHEN** 用户向左拖动图片栏与编辑栏之间的分隔条
- **THEN** 图片栏变窄，编辑栏相应变宽，文件列表宽度不变

### Requirement: 拖拽有最小宽度约束

拖动 SHALL 保证文件列表不窄于 150px、图片栏不窄于 220px、编辑栏不窄于 340px。达到下限后继续拖动 MUST NOT 让对应栏消失或出现负宽度。

#### Scenario: 拖到编辑栏下限
- **WHEN** 用户持续向左拖动右分隔条
- **THEN** 图片栏停在最小宽度，编辑栏不再继续变窄

### Requirement: 宽度记忆与复位

拖拽结束后的栏宽比例 SHALL 存入本机 `localStorage`，刷新页面后 SHALL 恢复。分隔条 SHALL 支持双击或聚焦后按 `Enter` 恢复当前断点的默认比例，并清除已保存的比例。

存储值缺失或非法（非 JSON、比例不在 0–1 之间）时 SHALL 忽略并使用 CSS 默认比例，MUST NOT 抛错或把栏宽写成 0。

#### Scenario: 刷新后保持
- **WHEN** 用户拖动分隔条后刷新页面
- **THEN** 三栏宽度与刷新前一致

#### Scenario: 双击复位
- **WHEN** 用户双击任一分隔条
- **THEN** 三栏回到当前断点的默认比例

#### Scenario: 存储损坏
- **WHEN** `localStorage` 中的栏宽值不是合法比例
- **THEN** 页面按默认比例渲染，不出现空白栏

### Requirement: 窄屏回退堆叠，分隔条不可见

宽度小于 992px 时，三栏 SHALL 回退为原来的纵向堆叠布局，两条分隔条 MUST 隐藏且不接收指针事件。缩窄窗口时已保存的宽屏比例 MUST NOT 破坏堆叠布局；重新回到宽屏后 SHALL 恢复该比例。

#### Scenario: 窄屏隐藏分隔条
- **WHEN** 浏览器宽度小于 992px
- **THEN** 文件列表、图片栏、编辑栏上下堆叠，看不到分隔条

#### Scenario: 回到宽屏恢复
- **WHEN** 用户从窄屏重新拉宽到 992px 以上
- **THEN** 三栏并排并恢复之前保存的宽度比例

### Requirement: 分隔条可用键盘操作

每条分隔条 SHALL 暴露 `role="separator"`、`aria-orientation="vertical"`、可聚焦的 `tabindex` 与当前比例的可读描述。聚焦后左右方向键 SHALL 以 12px 步长调整（按住 `Shift` 时为 2px），`Enter` SHALL 复位。

#### Scenario: 键盘微调
- **WHEN** 分隔条获得焦点后按右方向键
- **THEN** 对应栏变宽一个步长，比例同步保存

---
name: "frontend-doc-first"
description: "前端设计开发前先读框架官方文档，优先用官方组件/模式而不是自创实现。Invoke when doing any frontend UI design, building new pages/components, or choosing components for Vue/React/Element Plus/Ant Design projects."
---

# Frontend Doc-First（前端官方文档优先）

做任何前端 UI 设计或组件选型前，**先查阅所用框架/组件库的官方文档**，再开始设计。禁止跳过文档直接凭记忆自创 UI 结构。

## 为什么

- 组件库官方文档里有现成的解决方案（如 Element Plus 的 `el-menu-item-group` 分组、`el-sub-menu` 内嵌子菜单、`el-cascader` 级联选择），自创实现往往丑、交互差、风格打架
- 官方组件自带主题、无障碍、边界处理，自创的没有
- 曾经的教训：手写 sticky 侧栏二级导航被用户痛批「丑到爆」，官方 `el-menu-item-group` + `el-sub-menu` 一行配置就解决了

## 执行流程

1. **识别技术栈**：从 package.json 确认框架与组件库版本（如 element-plus ^2.9.1）
2. **先查文档再设计**：开始设计 UI 前先检索官方文档，确认目标 UI 有没有现成组件
   - Element Plus: https://element-plus.org/zh-CN/component/overview.html
   - Ant Design: https://ant.design/index-cn
   - Vite / Vue Router / Pinia 等同理，看官方文档
3. **给总风格设计**：基于官方组件确定整体布局模式（侧栏/分组/抽屉/标签），输出一个简短的风格约定再动手
4. **实现时跟随设计**：不自创交互模式，组件用法以官方文档为准（props 名、插槽、事件）

## 常见坑（本项目踩过）

- `el-collapse-item` 的 `name` 不会渲染为 DOM id，DOM 定位需按顺序索引
- `el-input-number` 有加减按钮，"留空=不限"语义应该用纯 `el-input` + placeholder 实现
- element-china-area-data 的 `regionData` value 是行政区划代码，文本级联要用 `pcaTextArr`
- 直辖市数据结构是 `[北京市, 市辖区, 朝阳区]`，匹配逻辑要跳过"市辖区"层

## 用户红线

- 不要把多个配置项糊在一个卡片里
- 不要反人类的输入交互（加减按钮选薪资、"999=不限"这种魔法值暴露给用户）
- 不要自创侧栏/导航样式，优先官方菜单组件

# 0011 · 动效参数单一所有者，动效只用于状态变化

状态：已采纳，2026-10-19。

界面需要克制的动效：数值变了、页签切了、步骤走了、状态确认了，才给一点位移或淡入，让人跟得上；
内容本身出现、列表逐条入场、背景动效一律不做。这些写进 DESIGN.md 的「动效」一节。

动效参数（时长、缓动、是否允许减少动效）只有一份来源：`frontend/src/utils/motion.js`；
CSS 侧的时长在 `frontend/src/styles/index.css` 的 `--dur-*` 令牌里。两处数值一一对应，改一处要改两处。
这与 ADR-0008 同一思路：判断「系统是否要求减少动效」在 `utils/motion.js` 的 `prefersReducedMotion()`，
调用点不自己写 `matchMedia`。

否掉的替代方案：

- **引入动画库（motion-v / framer-motion）**。Nuxt UI 4 已经自带 `motion-v`，但它只在需要布局投影时才划算；
  本次的指示层只要 transform 与宽高两个属性的过渡，CSS 就够，还顺带白拿全局 `prefers-reduced-motion` 兜底。
  库方案还带来两个成本：多一条顶层依赖、指示层的位置在 flex 换行与字体加载时更难预测。最终没引新依赖。
- **用 Vue `<Transition>` 做步骤切换的进出场**。离场是异步的，新旧内容会短暂重叠，
  且「当前是第几步」在那一瞬是模糊的。改为只做入场（CSS keyframes），方向由前进/后退决定。
- **给金额做「从 0 滚上来」**。「无数据 → 有值」是内容出现不是数值变化，
  中间态会被读成真实余额，财务数字尤其不能这样。

降级路径是硬要求：测量不到位置时（`useSlidingIndicator` 的 `measured` 为假），
滑动高亮指示层不出现，选中样式由按钮自身承担；系统要求减少动效时，
CSS 过渡由 `styles/index.css` 的全局规则关停，JS 动效由 `prefersReducedMotion()` 直接给终值。

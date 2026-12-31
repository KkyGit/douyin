# BossAuto 改动档案

> 检索方式：Ctrl+F 模块名/症状关键词。条目格式见 `.trae/skills/changelog-first`。
> 改代码前先查这里，改完立即追加。

## v3.3.27 (2026-12-28)

- **[评论] 展开链接兜底改「放宽像素候选 + VLM 认展开编号」，移除固定比例框**：删除 `0.20w~0.55w / 0.20h~0.95h` 与 VLM 裸坐标；像素放宽条件找出「细横线+右侧灰字」候选行，画编号后请 VLM 认「展开N条回复/展开更多」的编号（`recognize_numbered_expand_link`），落点取对应候选的像素行中心，再过 `_inside_comments_panel` 动态护栏。
  涉及：`douyin_worker.py`(_relaxed_expand_rows_arr/_vlm_numbered_expand_center/_try_expand_replies) `vlm.py` `tests/test_douyin_worker.py`

- **[视频] 评论图标改按形状/语义识别，删除竖排序号兜底**：`_comment_bubble_score` 按「封闭亮轮廓 + 内部水平等距 2~4 个暗孔（三个点）」给每个图标打分，亮暗分界取本图标分位中点；判不出时才画红圈编号请 VLM 认哪个是评论气泡（`recognize_numbered_feed_icon`），落点仍取对应像素中心不让 VLM 报坐标；彻底删除 `merged[2]/merged[3]` 顺序依赖。
  涉及：`douyin_worker.py`(_comment_bubble_score/_vlm_numbered_feed_icon_center/_detect_feed_comment_icon_arr) `vlm.py` `tests/test_douyin_worker.py`

- **[视频] 移除自动关闭「连播」**：按用户要求由人工处理连播开关，删除 `_detect_autoplay_toggle_arr`、`_disable_autoplay_if_on` 及打开评论区/识别评论前的两处调用，不再点底部红色区域，避免不同屏幕下误点。
  涉及：`douyin_worker.py` `tests/test_douyin_worker.py`

- **[适配] 消息搜索条页面门控，排除视频顶部假灰条**：`_detect_dm_inbox_bar_arr` 增加页面门控（底部有私信输入条时不找顶部搜索条）+ 面板结构证据（贴右缘或左端贴近全高持续亮度边界），`_comments_tab_red_bounds` 改按细长度选红线避免把「关注」按钮当评论 tab；假条帧 dy_recover/dy_wait/dy_verify_recheck 均返回 None，真条帧 dy_inbox_wait/dy_inbox_settled 保持命中。
  涉及：`douyin_worker.py`(_detect_dm_inbox_bar_arr/_has_bottom_dm_input_arr/_sustained_panel_edge/_comments_tab_red_bounds/_right_panel_left_x) `tests/test_douyin_worker.py`（新增 1 例）

- **[评论] 评论 tab 红线锚定面板左界，修复误点作者头像进作品页**：视频右边缘亮度跃降比评论面板边界更强，导致裁剪从 1633 开始把左侧「AI/作者头像/爱心」操作列纳入，作者头像被当评论头像点开作品页。现 `_comments_tab_red_bounds` 动态检出顶部评论红线并以红线宽度推导面板左界（dy_2 得 2139），Hough 兜底仅允许落在大圆层已确认的头像列上；同时修复同行多个大圆时 `rows` 元组赋值 TypeError。
  涉及：`douyin_worker.py`(_comments_tab_red_bounds/_right_panel_left_x/_detect_comment_avatars_arr) `tests/test_douyin_worker.py`（新增 1 例）

- **[评论] 按「每行左侧大圆」识别头像，消除表情/笔画小圆爆量**：`_avatar_layer_by_size_gap` 不再按尺寸簇数量投票，改为对近圆块尺寸聚类后取最大断层之上的大圆层（文字笔画/表情小圆全在断层之下），单独剔除低饱和的巨大灰白伪块；同一行只保留最左侧大圆，允许主评论与缩进回复两列、单成员列保留。dy_23/dy_24 从 68/53 个假头像恢复为精确 4 个。
  涉及：`douyin_worker.py`(_avatar_layer_by_size_gap/_avatar_scale_cluster/_detect_comment_avatars_arr) `tests/test_douyin_worker.py`（新增 1 例）

- **[去重] 收敛为纯抖音号判重，移除头像签名身份键**：全零/低方差头像签名落库曾导致后续用户被误判重复、点进主页立即退出；现移除 `avatar_sig` 的落库、索引与判重逻辑，判重只用 `douyin_uid`（uid 不可读时回退昵称），并给 `_pending_uid` 绑定当前 `_pending_user`、换用户与返回评论区时清理，杜绝跨用户串号。
  涉及：`database.py` `douyin_worker.py` `tests/test_douyin_worker.py`（新增 1 例）

- **[去重] 抖音号误读校验**：`normalize_douyin_uid` 拒绝带「万/千/k/w/.」等数量单位的文本；Worker `_sanitize_profile_uid` 拒绝与同页作品/关注/粉丝/获赞数相同的抖音号，避免 VLM 把统计数字误当身份主键污染去重，失败时回退头像签名/昵称。
  涉及：`database.py` `douyin_worker.py` `tests/test_douyin_worker.py`（新增 1 例）

- **[去重] 抖音号主键 + 头像/符号兜底，修复纯表情昵称反复私信**：中心库 `douyin_messages` / `douyin_click_events` 增 `douyin_uid`、`avatar_sig` 列与 `(account, douyin_uid)` 索引（幂等迁移，PostgreSQL/SQLite 兼容）；主页阶段读取 `douyin_id` 先按 uid 精确判重再决定是否点私信，发送落库写入 uid/头像签名；`is_douyin_user_messaged_recently` 按 uid → 头像 → 昵称优先级判重；纯表情/符号昵称归一化退化为去空白/变体符的符号身份键，不再归一化为空导致内存与数据库去重短路。
  涉及：`database.py` `douyin_worker.py` `tests/test_douyin_worker.py`（新增 2 例）

- **[评论] 巨大输入条伪块绑架直径标定导致瞎点头像**：底部输入条粘连成 351×267 近圆块时，`max(side)*0.5` 噪声下限被抬到 154.5，真实 94px 头像全被滤掉，直径误标定为 309px，Hough 兜底按 108~263px 半径在文字上找假圆心，出现连续点同一昵称却进不了主页。修复：`_avatar_scale_cluster` 改为「圆度 + 相对本图噪声的色彩显著性 + 同尺寸同列支持度」筛出可信头像块后再聚类主尺度；候选尺寸带相对稳健主尺度推导；Hough 半径改由主簇边长范围推导，不再用固定比例，且彻底移除 `max(side)` 标尺。
  涉及：`douyin_worker.py`(_near_square_blobs_arr/_avatar_scale_cluster/_calibrate_avatar_diameter/_detect_comment_avatars_hough_arr/_detect_comment_avatars_arr) `tests/test_douyin_worker.py`（新增 1 例）

- **[评论] 单列大头像被按列成员数误杀导致漏点用户**：主评论头像（更大、靠左）与展开回复头像（更小、右缩进）混排时，主评论列本屏只有 1 个头像，`keep = [c for c in cols if len(c) >= 2]` 将其当噪声丢弃，滚动后该用户被跳过。修复：去掉「同列 ≥2」及成员数相关硬规则，改为每个近圆候选独立按画面证据判定——实心度更接近圆(π/4)而非方块(1)排除了圆角方块 AI 图标；色差/纹理相对本图背景 MAD 噪声基线、尺寸簇支持度相对本图分布共同确认，允许多个头像尺寸簇共存。全程无写死像素/数量阈值。
  涉及：`douyin_worker.py`(_near_square_blobs_arr/_calibrate_avatar_diameter/_detect_comment_avatars_arr) `tests/test_douyin_worker.py`（新增 1 例）

- **[适配] 去掉面板/头像/展开链接的写死阈值，改全自适应**：根因是视频顶部同色灰横条被误认成消息搜索条，而 `_right_panel_left_x` 硬排「搜索条优先」导致裁剪把视频包进来，进而头像尺寸阈值/Hough 半径/横线搜索带全部按错误宽度放大，出现连续滚动、假头像点停视频、漏检展开回复。修复：面板边界改为「灰条下方背景一致性 + 逐行持续亮度跃降」双证据投票（按本图 MAD 与动态范围判显著性，无硬优先级与固定亮度阈值）；头像直径由本图近圆块尺寸聚类自标定，驱动尺寸筛选、Hough 半径与展开链接全部几何比例；展开文字用最大连续宽度区分「展开N条回复」与操作行「回复/分享」；头像与展开链接点击前统一过动态面板内护栏。
  涉及：`douyin_worker.py`(_right_panel_left_x/_noise_baseline/_near_square_blobs_arr/_calibrate_avatar_diameter/_calibrate_diameter_from_heights/_estimate_scale_from_text_height/_detect_comment_avatars_arr/_detect_comment_avatars_hough_arr/_detect_comment_expand_links_arr/_inside_comments_panel/_action_pick_commenter/_try_expand_replies) `tests/test_douyin_worker.py`（新增 1 例）

- **[评论] 从机误点视频画面导致暂停 + 展开后漏检头像跳过回复用户**：展开链接像素候选未校验是否在评论面板内，面板左边界外侧的视频灰线被当成「展开N条回复」点击；头像连通域与昵称文字粘连/尺寸失配时只检出 1 个，导致展开出的回复用户被直接滚过。修复：新增 `_expand_link_inside_comments` 三重动态校验（评论面板左边界、头像列右侧、候选亮度接近面板背景）拦住视频区假链接；新增 `_detect_comment_avatars_hough_arr` 在连通域无法形成头像竖列时用 Hough 圆列兜底，半径/间距按裁剪宽度比例自适应。全程不写死坐标或屏幕阈值。
  涉及：`douyin_worker.py`(_expand_link_inside_comments/_detect_comment_avatars_hough_arr/_detect_comment_avatars_arr/_try_expand_replies) `tests/test_douyin_worker.py`（新增 2 例）

- **[私信] 消息列表里找不到目标会话（从机实测）**：主页第一次点「私信」弹出「消息」会话列表，目标用户不在列表内，原有搜索/滚动 3 页仍找不到。修复：主页+消息列表并排且动态检出面板关闭 X 与主页私信按钮时，先关闭消息列表再点一次主页私信，抖音会直达该主页用户的个人聊天，跳过列表搜索；未直达则回退原有搜索/滚动。全程动态锚点，不写死坐标或比例。
  涉及：`douyin_worker.py`(_locate_profile_dm_button/_try_direct_dm_by_reopen/_action_send_dm/_action_on_profile) `tests/test_douyin_worker.py`（新增 2 例）
- **[私信] 关消息列表后悬停弹出「举报账号/拉黑」菜单挡住私信按钮**：关闭消息面板后主页撑满窗口，原关闭 X 位置正好落到「分享主页 …」上，悬停弹出菜单覆盖灰色私信按钮。修复：关列表后立刻把光标移到动态计算的标题栏空白安全点；像素未检出私信按钮时先用 VLM 判弹出菜单，命中则点击空白区关闭并重新移开光标，再点私信，避免误点「举报/拉黑」。
  涉及：`douyin_worker.py`(_profile_neutral_point/_park_cursor_off_profile_actions/_has_profile_popup_menu/_try_direct_dm_by_reopen) `tests/test_douyin_worker.py`（新增 1 例）

- **[评论] 折叠回复未展开导致漏点**：评论区「展开2条回复/展开4条回复/展开更多」下的回复头像不可见，本屏处理完就滚动跳过。修复：滚动前用 VLM 定位一条展开链接点击（每轮一条，逐层展开），下一轮重新识别露出的回复头像走同一点击流程；配对兼顾 x 以区分缩进回复头像，点击后画面不变则放弃展开改滚动。
  教训：一层层展开靠状态机逐轮推进，不能在同一屏按旧坐标连点多个展开链接
  涉及：`douyin_worker.py`(_try_expand_replies/_action_pick_commenter) `vlm.py`(_PROMPT_DOUYIN_COMMENTS) `tests/test_douyin_worker.py`（新增 2 例）
- **[启动脚本] 误报端口 8088 已占用**：`lsof -ti :8088` 把 CLOSED 客户端连接算进占用，导致重启被拒。修复：统一用 `lsof -nP -iTCP:8088 -sTCP:LISTEN -t` 只认 LISTEN。
  涉及：`start_server.sh`(start/stop/status)
- **[窗口] 鼠标不动（选中 Typora 文档窗当抖音）**：`find_douyin_window` 按「抖音」子串匹配，选中 `抖音截流文档.md`，截图全是文档 → 状态 other → 只按 Esc 不产生鼠标动作。修复：标题严格匹配「抖音/抖音 - .../douyin.com」并优先抖音客户端/浏览器进程，拒绝文档窗子串命中。
  教训：窗口匹配不能用宽泛子串，文档标题里带产品名是最常见的抢窗来源
  涉及：`browser.py`(_is_douyin_title/find_douyin_window) `tests/test_douyin_worker.py`（新增 1 例）
- **[视频] 播放中自动连播轮播切走当前视频**：进评论区前视频仍在播放，播完自动切下一条导致评论识别错位。修复：`_action_open_comments` 先判左下角播放/暂停图标（两条竖杠=播放中，三角=已暂停），播放中先点暂停按钮；像素不确定时回退 VLM `detect_douyin_play_state`，不盲点。
  涉及：`douyin_worker.py`(_detect_video_play_state_arr/_pause_video_if_playing) `vlm.py`(_PROMPT_DOUYIN_PLAY_STATE) `tests/test_douyin_worker.py`（新增 2 例）
- **[评论] 展开链接没点中反而进了头像主页**：VLM 找「展开1条回复」把坐标给到 (2451,255)，实际点在吉泰头像上进了 profile。修复：改为像素检测「细灰横线+右侧展开文字」直接定位链接（实测 dy_2.png 命中 5 条，y=493/784/1075/1367/1658），VLM 兜底坐标若落在头像列则拒绝点击。
  教训：展开链接的 y 坐标不能用 VLM 猜，横线像素特征是确定性的
  涉及：`douyin_worker.py`(_detect_comment_expand_links_arr/_try_expand_replies) `tests/test_douyin_worker.py`（新增 2 例）
- **[视频] 暂停后又自动播放/轮播**：开场点暂停确实生效(dy_2 为▶)，但从主页返回评论区后视频自动恢复播放(dy_7 又为❚❚)，且「连播」一直红色开启。修复：新增 `_detect_autoplay_toggle_arr` 像素识别红色连播开关并点击关闭；`_action_pick_commenter` 识别评论前再做一次像素级关连播+暂停（不调 VLM）。
  涉及：`douyin_worker.py`(_detect_autoplay_toggle_arr/_disable_autoplay_if_on/_pause_video_if_playing) `tests/test_douyin_worker.py`（新增 2 例）
- **[私信] 消息列表盲点第一行发错人**：固定等 `inbox_settle` 后盲点第一行会话，目标用户还在列表第二行时点到「辽峰 葡萄」，发送前校验才放弃。修复：VLM `find_douyin_conversation` 轮询识别目标昵称的会话行并点其中心；识别不到就不点任何会话，保留发送前昵称校验兜底。
  教训：消息列表行序不可假设，必须先按昵称认准行再点
  涉及：`vlm.py`(_PROMPT_DOUYIN_FIND_CONVERSATION/find_douyin_conversation) `douyin_worker.py`(_action_send_dm) `tests/test_douyin_worker.py`（改 1 例、新增 1 例）
- **[评论] 回评论区后展开链接迟迟不点**：展开只在「本屏候选全部处理完才触发」，回评论区后直接进周期等待；另外消息列表 VLM 曾把搜索栏 (2712,404) 当成会话行导致打开会话超时。修复：点完头像返回后设 `_expand_before_next_avatar`，下一轮先用像素检测展开一条折叠回复（不回退 VLM），展开与点头像交替推进；VLM 会话坐标必须落在检测到的首行及下方，否则继续等待不点。
  涉及：`douyin_worker.py`(_action_pick_commenter/_try_expand_replies/_action_send_dm) `tests/test_douyin_worker.py`（新增 2 例）
- **[搜索] 弱网搜索页还在转圈就交回主流程**：`_wait_for_search_results` 只等 `after_open_comments=2s`，13:58 实测 2s 时仍是加载中（4s 后才出结果），导致「未找到第一个搜索结果视频」进而误点纠正。修复：原地轮询至多 15s 直到封面检出，并每 3s 打进度；点开视频后也等待搜索网格消失（至多 8s）再判重试。
  涉及：`douyin_worker.py`(_wait_for_search_results/_search_and_open_video) `tests/test_douyin_worker.py`（新增 1 例）
- **[私信] 会话列表 VLM 把顶部搜索框当会话行导致任务熔断**：14:10~14:11 目标「科技---」实际在第二行(y≈544，见 dy_24.png)，VLM 每轮却返回 (2710,~280) 搜索框坐标，被行区域校验拦下后反复重试，连续 15 步无进展自动停止。修复：VLM 输入裁剪到会话列表区域 `(0.75, list_top, 1.0, 0.98)` 排除搜索框，提示词明确图中只有会话行；连续两次定位不到则标记 `failed_skipped` 退回评论区处理下一个用户，不再卡死熔断。
  教训：VLM 输入范围要先剔除易混淆的 UI 元素；定位失败要有上限并降级继续，不能无限重试到全局熔断
  涉及：`vlm.py`(_PROMPT_DOUYIN_FIND_CONVERSATION) `douyin_worker.py`(_action_send_dm/_inbox_locate_failures) `tests/test_douyin_worker.py`（新增 1 例）
- **[评论] 多次展开时头像列横移导致大量漏点**：14:43~14:45 在 4913 条评论的视频上实测，展开链接连续点击正常（6 次），但评论面板布局变化使头像列从裁剪 x≈118 漂到 x≈210，超出 `_detect_comment_avatars_arr` 固定 4%~22% 的搜索范围，VLM 认出的用户大量因「头像不在可见头像列」被跳过（20 次），并触发 4 次误点纠正。修复：搜索范围放宽到 2%~34%，圆形连通块按 x 聚类，只保留垂直成列的主评论列与缩进回复列（最多两列），剔除底部输入框等零散单块误检；实测 dy_31 检出 6 个、dy_7 同时检出主列与缩进回复列。
  教训：头像列位置不能按固定比例假设，放宽搜索范围后必须用「成列」先验过滤误检
  涉及：`douyin_worker.py`(_detect_comment_avatars_arr) `tests/test_douyin_worker.py`（新增 1 例）
- **[评论] 展开链接误把头像圆当灰横线空点**：14:48~14:51 在 4913 评论视频上复测，头像列检出恢复（漏点从 20 降到 3），但无展开链接的屏幕仍被 `_detect_comment_expand_links_arr` 误检出 4 条并空点 2 次（头像圆上缘的水平灰段被当成横线）。修复：细灰横线增加垂直厚度判据（仅 1~2px 高、上下 3px 无同宽段）、宽度/区间约束（实测 x=176..227 宽 52px）以及与头像中心 y 不重合（±35px）过滤；头像检测同步收紧近圆宽高比 0.8~1.25、尺寸上限 0.10w，避免「头像+昵称连体块」冒充头像列。实测 manual_check.png 只命中 2 条真实展开链接，dy_23/test_shifted 无误检。
  教训：像素特征要靠「形状+位置+互斥」组合判定，单看一行灰像素宽度会把头像圆上缘当细横线
  涉及：`douyin_worker.py`(_detect_comment_expand_links_arr/_try_expand_replies/_detect_comment_avatars_arr)
- **[状态] 评论区被误判成私信面板，反复「打开→关闭评论区」**：14:58 搜索「光头强」视频实测，评论图标点击后加载略慢超过 2s 触发 `_verify_state` 纠正；此时评论区正文亮图（蛋糕缩略图）把 12%~90% 高度区的暗色占比压到 0.797，卡在 0.80 硬阈值下使 `_has_comments_tab` 返回 False，底部输入框随即被判成 `dm`，误点纠正点右上角 X (2971,47) 把刚打开的评论区关掉回到 feed，下一轮再打开，形成循环。修复：暗面板只取顶部 tab 行区域(2%~20% 高度)判断、门槛 0.70，评论红线保留决定性判据。实测 dy_recover_start.png / dy_comments_wait.png 均判 comments，feed/profile/dm 不受影响。
  教训：状态分类的暗色占比不能取包含正文图片的整块区域，硬阈值边界（0.797 vs 0.80）会让真实页面突然翻转类别
  涉及：`douyin_worker.py`(_has_comments_tab) `tests/test_douyin_worker.py`（新增 1 例）
- **[状态] 评论区/私信面板判定加固（组合特征 + 超时复核）**：输入条单一特征不足以区分两者（评论区「留下你的精彩评论吧」与私信输入条同色），且 `_verify_state` 超时即纠正会把刚打开的评论区反向关掉。修复：① 新增 `_has_dm_panel_signature`，私信面板须同时具备左上返回箭头与右上角标题栏 X（y 落在 6%~14%h，排除评论区/主页顶部 2.5%h 的图钉或关闭 X），缺一即不判 dm、交回 VLM；② `_verify_state` 超时后先重截，像素或 VLM 命中预期页面就取消误点纠正；③ `_recover_to_safe_state` 点击关闭 X 前同样校验标题栏高度，顶部 X 一律改按 Esc。实测 dy_4/dy_5=dm、dy_recover_start/test_shifted=comments、dy_6/dy_9=profile、dy_7/dy_8=feed；全量 83 passed。
  教训：相似面板不能靠单一共享元素分类，必须多特征互斥；动作超时不等于误点，纠正前要先复核当前画面
  涉及：`douyin_worker.py`(_has_dm_panel_signature/_classify_pixel_state_arr/_verify_state/_recover_to_safe_state) `tests/test_douyin_worker.py`（新增 2 例、更新 5 例合成图）
- **[状态] 主页叠加私信面板被误判评论区，一直滚动不发送**：15:17 对「🍉.」点私信后私信面板已打开（超时复核 VLM 确认 dm），但 dy_48 中主页「关注」红按钮左边缘 (x=2523..2539, y=167..168, 宽 17px) 落入 `_has_comments_tab` 的红线区间 0.71~0.84w 且满足宽度下限 10，误判为 comments → 第 48~51 轮反复「评论面板未识别到用户，向下滚动加载更多」，私信面板一直不关闭也不发送。修复：评论红线 x 收窄到 0.71~0.79w、宽度下限提到 30px（实测评论红线宽 58px）；`_classify_pixel_state_arr` 把「输入条 + 私信组合特征」提到评论红线之前。实测 dy_48~51=dm、dy_recover_start/dy_comments_wait=comments，全量 83 passed。
  涉及：`douyin_worker.py`(_has_comments_tab/_classify_pixel_state_arr)
- **[私信] 发送失败(红色感叹号)被误记为成功**：未互关用户触发抖音「对方回复或关注你之前，只能发送一条文字消息」限制时，蓝色气泡(RGB≈75,151,243)左侧出现 28x28 红色感叹号圆 ❗(RGB≈237,77,101)，但 `_action_send_dm` 点完发送直接记 `total_applied` 并写库去重。修复：新增 `_detect_dm_send_failure_arr`，按「红色近圆 + 右侧 4~40px 紧邻蓝色气泡」组合判定；发送后重截核验，命中则记 `failed_skipped`、不写 `douyin_messages`、关联点击事件记 failed、走关面板→回主页→回评论区。实测真实失败截图命中 True，正常 dm/主页/评论区均 False；全量 85 passed。
  涉及：`douyin_worker.py`(_detect_dm_send_failure_arr/_action_send_dm) `tests/test_douyin_worker.py`（新增 2 例）
- **[评论] 折叠回复改为连续逐级展开（循环往复）**：原逻辑点完头像返回后每轮只展开 1 条就退出展开阶段去点下一个头像（「展开1条↔点1个头像」交替），15:15 实测同屏 7 条/5 条展开链接也只点 1 条；点击无效或到 users_per_video 上限时剩余链接被跳过。修复：`_expand_before_next_avatar` 在连续展开阶段保持 True，每轮点一条最上方展开链接并 return，直到 `_try_expand_replies` 返回 False（无链接或同位置点击无效）才退出展开、点新露出的回复头像，点完头像再次进入展开阶段，循环往复。
  涉及：`douyin_worker.py`(_action_pick_commenter) `tests/test_douyin_worker.py`（新增 1 例、改 1 例）
- **[搜索] 鼠标长时间不动（卡在顶部搜索框 VLM 识别）**：15:41 任务 `iterations=0, click_count=0`，15:41:26 发出远程 VLM `find_douyin_element` 找顶部搜索框，至 15:41:49 用户停止时仍未返回（远端超时 30s），期间无任何点击；同时 `抖音窗口前置失败(退避 0.0s)` 属本环境常态、不影响点击落点。修复：新增 `_detect_top_search_box_arr` 用灰蓝圆角长条最大连通域（实测 x=991..1997, y=14..98, RGB≈57,58,67）毫秒级定位搜索框，仅像素失败才回退 VLM。实测 dy_search_start.png 返回 (1494,56)，全量 87 passed。
  教训：固定 UI 元素不要远程 VLM 优先，30s 超时会表现为「鼠标完全不动」
  涉及：`douyin_worker.py`(_detect_top_search_box_arr/_search_and_open_video) `tests/test_douyin_worker.py`（新增 1 例）
- **[搜索/停止] 卡在视频详情页不点评论区，停止按钮无效**：15:45 搜索打开「单身奶爸」视频后 dy_1.png 为 feed 页，但像素分类返回 None → 回退 `vlm.detect_douyin_state`，远端 DeepSeek 30s 超时×3 重试（15:47:08 第 1 次 Read timed out），期间不点评论图标；且停止请求只在轮次间隙检查，VLM 重试链不响应导致「停止任务没用」。修复：① `_run_real_iteration` 像素未命中时先按右侧评论气泡直判 `feed`（dy_1 命中 (2931,1247)），跳过 VLM；② `_action_open_comments` 暂停判断改纯像素、不回退 VLM；③ `VLMEngine.stop_check` 由 worker 注入 `_is_stopped`，远端超时重试前/后立即中止。
  教训：远端 VLM 超时重试链必须可中断，否则停止接口形同虚设；固定 UI 状态（feed）优先像素直判
  涉及：`douyin_worker.py`(_run_real_iteration/_action_open_comments) `vlm.py`(_call_with_retry) `tests/test_douyin_worker.py`（新增 2 例）
- **[模型] DeepSeek 多模态冷请求偶发读超时导致评论识别卡住**：15:58 任务在「评论面板：识别评论用户」卡 60s 报 `api.deepseek.com Read timed out`，停止按钮因阻塞读也要约 57s 才生效。实测账号下仅 `deepseek-flash` 支持图像（`deepseek-v4-pro` 会把私信面板误判成 comments），冷请求约 1/3~2/3 挂起、重试常 1~2s 命中缓存返回。修复：`timeout 60→20s`、`max_retries 2→3`，评论裁剪图 `_call_with_retry` 限宽 1200（COMMENTS_MAX_WIDTH）降低长尾；停止最多等一次读超时即生效。
  教训：远端多模态偶发挂起无法靠换同厂模型根治，短超时+多次重试比长超时更有效
  涉及：`config/model_config.yaml` `vlm.py`(recognize_douyin_comments) `tests/test_douyin_worker.py`（新增 1 例）
- **[后台] 新增「实时日志」页面**：任务中途偶发卡住时只能翻 `douyin_dm.log`（已 255MB）无法判断是在节奏等待还是远端超时。新增 `GET /api/logs/tail` 从文件尾倒读+字节 offset 增量拉取（支持级别/关键词过滤、主日志/坐标埋点切换、文件白名单），前端新增 `/logs` 页面每秒刷新、自动跟随，并自动在相邻日志间隔 ≥3s 处插入「静默 Xs」提示行、高亮等待/超时记录。
  涉及：`api/logs.py`(新增) `api/router.py` `frontend/src/views/Logs.vue`(新增) `frontend/src/router/index.ts` `frontend/src/layouts/MainLayout.vue` `tests/test_logs_api.py`(新增 2 例)
- **[日志] 新增用户操作流水**：昵称/点击按钮/判断结果/私信内容/最终结论原本散落在 STEP、action、校验等多条日志里难以对照。在 `douyin_worker.py` 增加 `_flow_start/_flow_add/_flow_skip/_log_flow`，每个用户按关键节点输出 `[流水] 用户=「X」 | 按钮=... | 判断=... | 私信=... | 结果=...`（覆盖未点击跳过、头像、私信按钮、会话行、身份/发布日期/对象校验、发送按钮、红色感叹号失败与成功）；实时日志页新增「操作流水」表格视图按列展示。
  涉及：`douyin_worker.py`(_log_flow/_flow_start/_flow_add/_flow_skip 及各动作节点) `frontend/src/views/Logs.vue` `tests/test_douyin_worker.py`（新增 1 例）
- **[多机] 各机独立点击 + 增量汇总到主电脑**：新增 `POST /api/sync/ingest` 与 `GET /api/sync/status`，两业务表加 `sync_key` 唯一索引（`machine_id:table:remote_id`）保证幂等，并映射从机 `click_event_id` 到主库 id；新增零依赖从机上报脚本 `sync_report.py`（按 id 游标增量上报，支持 `--once`/`--interval`/`--token`），主库历史/统计/报表直接汇总展示。可选 `SYNC_TOKEN` 鉴权。
  涉及：`api/sync.py`(新增) `api/router.py` `models/database.py` `sync_report.py`(新增) `README.md` `.gitignore` `tests/test_sync_api.py`(新增 2 例)
- **[适配] 新机屏幕尺度自适应与一键自检**：原绝对像素阈值按 3024 宽标定，1920×1080 等新机漏检/误检。修复：`browser.py` 截图后等比归一化到 3024 宽再做像素检测，并以归一化尺寸 ÷ 窗口矩形校准点击坐标缩放；新增 `POST /api/calibration/check` 与「实时日志 → 屏幕自检」按钮，输出窗口矩形、归一化尺寸、换算系数及头像/展开链接/评论图标/发送失败感叹号命中数与建议；迁移清单补分辨率/缩放查看命令。
  涉及：`browser.py`(take_douyin_screenshot) `api/calibration.py`(新增) `api/router.py` `frontend/src/views/Logs.vue` `docs/新机迁移清单.md` `tests/test_screen_adaptation.py`(新增 2 例)
- **[多机/数据库] Docker PostgreSQL 中心库直连（替代本机数据库与定时汇总）**：主电脑用 `docker-compose.yml` 起 `postgres:16`（容器 `douyin_center_db`，卷 `douyin_pgdata`，端口 5432），各机 `.env.local` 配同一条 `DATABASE_URL` 直连主库，关键词/话术仍各机本地独立。修复：`models/database.py` 增加 SQLAlchemy 引擎与幂等建表，`?` 占位符转 `:p0/:p1`、SQLite `date()`/`datetime('now','localtime',?)` 改写为通用参数范围查询、PostgreSQL INSERT 用 `RETURNING id` 拿自增 id、replied/converted 用 0/1 整数避免 boolean=integer 报错；中心库模式下 `/api/sync/ingest` 禁用上报；启动脚本 `start_server.sh`/`start_server.ps1` 读取 `DATABASE_URL`；补 `.env.example` 并重写 README 与迁移清单。
  教训：跨 SQLite/PostgreSQL 不能只换占位符，日期函数、布尔比较、自增 id 返回三处最易在 PostgreSQL 报错；中心库直连后全局去重即时生效，不再需要 `sync_report.py`
  涉及：`docker-compose.yml`(新增) `.env.example`(新增) `models/database.py` `api/sync.py` `start_server.sh` `start_server.ps1` `requirements.txt` `README.md` `docs/新机迁移清单.md` `tests/test_center_db.py`(新增 4 例)
- **[文档] 迁移清单补充运维与多机口径**：补主机固定 IP / Docker 开机自启 / 主机不休眠 / 5432 端口冲突改映射 / pg_dump 备份恢复；明确前端关键词配置优先级、`account` 与抖音登录账号一一对应、同账号跨机共享去重、各机时区统一 `Asia/Shanghai`、从机连通性验证需先 `cd backend`。
  涉及：`README.md` `docs/新机迁移清单.md`
- **[多机/前端] 当前账号改为纯手动输入并记住**：原顶栏账号写死 `account_a`~`account_d` 下拉且不持久化，多机各自登录自己的抖音号时受限、刷新即丢。修复：`MainLayout.vue` 顶栏改为 `el-input`（无下拉，回车/失焦生效，缺账号时自动聚焦全选），`account.ts` 移除预设枚举并将当前账号写入 `localStorage` 自动恢复，清空账号可看全部合计。后端与库表本就接受任意字符串，无需改动。
- **[多机/统计] 按账号汇总（不记录机器 ID）**：主机要看到底哪些账号打了、各发多少，从机要看自己当天数据及登了几个账号。新增 `GET /api/stats/accounts`（按日期返回 `account_count`、`accounts`、各账号明细与全账号合计），`/api/stats/today` 账号留空返回全部合计；前端控制台新增「今日各账号汇总」表格与活跃账号数标签、顶栏可清账号看总计，私信历史新增账号筛选。无需改库表或 worker。
  涉及：`api/stats.py` `frontend/src/api/stats.ts` `frontend/src/views/Dashboard.vue` `frontend/src/views/History.vue` `frontend/src/stores/account.ts` `frontend/src/layouts/MainLayout.vue` `tests/test_douyin_stats.py`(新增 1 例)
- **[多机] 主机/从机视图区分（ROLE=host）**：主电脑 `.env.local` 设 `ROLE=host` 后 `/api/health` 返回 `role=host`，顶栏显示「主机汇总」并展示全账号汇总表；从机不设 ROLE 显示「从机视图」，只展示本机今日用过的账号明细与「今日登了几个账号」（按日期记在浏览器 localStorage，任务启动时记录），不显示其他机器的全账号数据。无需 `machine_id`、不改库表。
  涉及：`api/router.py` `frontend/src/stores/system.ts`(新增) `frontend/src/stores/account.ts` `frontend/src/layouts/MainLayout.vue` `frontend/src/views/Dashboard.vue` `frontend/src/views/Monitor.vue` `.env.example` `README.md` `docs/新机迁移清单.md` `tests/test_douyin_stats.py`(新增 1 例)
- **[自检/窗口] 从机窗口最小化被误报成「回退 VLM」**：从机自检返回窗口矩形 `[0,-44,1920,0]`（高 44px）、归一化截图 `3024x69`、所有像素检测全灭，实际是抖音窗口最小化只截到标题栏窄条。修复：Win32 `is_frontmost` 用 `IsIconic` 排除最小化窗口，使 `bring_to_front` 执行 `SW_RESTORE/SW_MAXIMIZE`；自检先尝试前置窗口并输出 `window_health` 与「窗口高度异常/可能最小化」明确提示；截图高度 <200px 时写 WARNING 日志。
  涉及：`core/platform.py` `api/calibration.py` `core/browser.py` `tests/test_screen_adaptation.py`(新增 1 例、改 1 例)
- **[状态] 评论区像素兜底直判，减少回退 VLM**：主机自检在评论区已检出 3 头像/3 展开链接/输入条，但 `pixel_state` 仍为「未命中(需 VLM)」，从机网络不稳时表现为卡住不动。修复：`_classify_pixel_state_arr` 在排除 dm/profile/dm_inbox 后，若右侧评论面板检出 ≥2 个成列头像且有展开链接或输入条，直接判 `comments`，不再调用远端 VLM。
  涉及：`core/douyin_worker.py`(_classify_pixel_state_arr)
- **[排障] 从机一键诊断接口与小窗自动还原**：新增 `GET /api/diagnostics` 返回角色、中心库连通性、抖音窗口矩形/尺寸健康判断与最近 60 行日志，从机一条 curl 即可把结果发回主机分析；`browser.bring_douyin_to_front` 对「已在前台但尺寸过小」的窗口也强制走还原/最大化，不再因 is_frontmost 短路。
  涉及：`api/router.py` `core/browser.py` `tests/test_screen_adaptation.py`(新增 1 例)
  涉及：`frontend/src/layouts/MainLayout.vue` `frontend/src/stores/account.ts` `README.md` `docs/新机迁移清单.md`
- **[排障] 新增只移动鼠标的落点探针**：针对「主机可点击、从机完全不动」，新增 `POST /api/calibration/click-probe`，将归一化截图中心换算成屏幕坐标，调用系统光标移动后回读实际位置，返回 `target_screen/cursor_after/delta/mouse_move_ok/coordinate_scale`，全程不发送点击事件。以 ≤3px 偏差区分坐标/输入注入故障与后续点击事件故障；主机实测偏差 `[0,1]` 通过，从机结果可直接发回主机分析。
  涉及：`api/calibration.py` `docs/新机迁移清单.md` `tests/test_screen_adaptation.py`(新增 2 例，全量 106 passed)
- **[适配] macOS 外接屏窗口阴影导致点击偏移**：外接屏实测 `screencapture -l` 返回 `1472x865`（含阴影），窗口矩形为 `2720x1506`，两者宽高比不同；旧逻辑把含阴影整图映射到窗口矩形，评论按钮等落点偏移。修复：两条 macOS 窗口截图命令统一加 `-o` 去除阴影；实测去阴影截图 `1360x753`，宽高比与窗口矩形完全一致，归一化后 `3024x1674`、坐标系数 `1.111659`。
  教训：截图坐标映射前必须保证截图内容边界与窗口矩形一致，不能靠平均 X/Y 缩放吸收阴影边距
  涉及：`core/platform.py`(_grab_window_cli/grab_window_direct) `tests/test_screen_adaptation.py`(新增 1 例)
- **[视频] 新版「听抖音」导致评论图标误选收藏**：旧检测假定 5 个图标时第 3 个必为评论；新版候选变为 [爱心,评论,收藏,分享,听抖音]，实测误返回收藏 `(2934,1027)`。修复：优先按评论气泡轮廓内 3 个圆点孔洞识别，与相邻图标互斥，旧版简化图标才按顺序兜底；真实外接屏截图命中评论 `(2933,861)`。
  涉及：`core/douyin_worker.py`(_detect_feed_comment_icon_arr) `tests/test_douyin_worker.py`(更新 1 例，全量 107 passed)
- **[评论] 新版侧栏 AI 图标被误当评论头像**：外接屏实测点击「蕴生」头像落到了 AI 按钮 `(2195,549)`。根因：评论裁剪从 0.7w 起同时包含浅色操作栏与深色评论面板，AI 圆角方块 54x50 被判成唯一头像，而真实头像约 91x91 超过旧上限 90px；VLM 按最近邻配对到假头像。修复：按垂直亮度跃降自动定位评论面板左边界并在面板内搜索，头像尺寸上限放宽到 12%、下限 4%；真实截图检出 4 个评论头像且排除 AI。
  教训：评论头像检测必须先隔离面板边界，不能让面板外的功能图标参与头像配对
  涉及：`core/douyin_worker.py`(_detect_comment_avatars_arr) `tests/test_douyin_worker.py`(新增 1 例，全量 108 passed)
- **[前置] macOS 一键启动后未能切到抖音前台**：后台终端里 `NSRunningApplication.activateWithOptions_` 常被系统拒绝，且按中文应用名发 AppleScript 不可靠。修复：`bring_to_front` 读取进程 Bundle ID，依次尝试原生激活、`open -b <Bundle ID>`、`tell application id "<Bundle ID>" to activate`，并轮询确认 `frontmostApplication` 真正切到目标 pid；对沙箱拦截导致 `subprocess.run` 无返回的情况记录明确警告，不再盲目点击窗口顶边。
  教训：后台进程激活 GUI 应以 Bundle ID 为准，且必须回读前台 pid 验证；被沙箱拦截的环境要从用户自己的终端启动后端
  涉及：`core/platform.py`(_MacBackend.bring_to_front/_wait_frontmost) `tests/test_screen_adaptation.py`(新增 1 例，全量 109 passed)
- **[评论] AI 面板再次诱发展开链接与头像误点**：像素未找到展开链接时，VLM 把 AI 回答区 `(2640,320)` 误判为「展开N条回复」并打开 AI 面板；随后面板左侧 AI 图标 `(78,549)` 仍被当成头像，导致「莫须有」点错。修复：VLM 展开坐标必须落在裁剪区 X 20%~50%、Y 20%~95% 的真实评论列表区域；评论头像最小尺寸从 4%w 提到 6.5%w，排除约 54px 操作栏图标而保留 ≥63px 真实头像。
  教训：AI 面板与评论面板相邻时，语义兜底也必须有区域约束；不能只靠亮度边界区分头像列
  涉及：`core/douyin_worker.py`(_try_expand_replies/_detect_comment_avatars_arr) `tests/test_douyin_worker.py`(新增/更新 2 例，全量 110 passed)
- **[评论] 外接屏展开横线位置右移导致无法展开回复**：外接屏真实裁剪中横线在 x=308..364(0.37w)，旧检测器只查 16%~27%w（主机旧布局 x=176..227），因此漏检并误把 x≈243 头像圆边缘当横线，后续 VLM 又点到 AI 面板。修复：横线搜索带放宽到 16%~45%w、宽度 4.5%~10%w，按横向+纵向距离排除紧邻头像的伪横线，底部 92% 以后不再检测；VLM 兜底 X 上限同步放宽到 55%w。真实外接屏截图检出 3 条展开回复链接。
  教训：面板变宽后 UI 元素整体右移，不能把展开横线的相对 x 固定在主机标定区间
  涉及：`core/douyin_worker.py`(_detect_comment_expand_links_arr/_try_expand_replies) `tests/test_douyin_worker.py`(更新 1 例，全量 110 passed)
- **[状态/私信] 从机个人主页误判 dm_inbox 与置顶图钉误点循环**：从机实测已回到个人主页，右上「关注+私信」按钮 bbox≈(2298,156)-(2678,256) 满足 `_detect_dm_inbox_arr` 的灰搜索条 RGB/尺寸条件，而状态分类先判 `dm_inbox` 后判 `profile`；随后 `_action_close_dm` 直接调 `_detect_dm_close_x`，按右上最右侧亮块选中 y≈0.03h 的置顶图钉而非 y≈0.087h 的关闭 X，点击后画面不变形成循环。修复：新增「红色关注+灰色私信」按钮对识别并优先判 `profile`；关闭 X 的像素与 VLM 兜底均限制在 6%~14%h 标题栏区间，顶部图钉一律排除并降级 Esc。
  教训：主页按钮与消息搜索条灰度和尺寸重叠时，必须靠组合按钮对互斥；关闭 X 检测不能只按最右侧亮块选点
  涉及：`core/douyin_worker.py`(_has_profile_action_pair_arr/_classify_pixel_state_arr/_detect_dm_close_x_arr/_action_close_dm) `tests/test_douyin_worker.py`(新增 3 例) `tests/test_center_db.py` `tests/test_sync_api.py`(动态化测试日期，全量 113 passed)
- **[私信] 历史会话不在消息列表第一行导致等待/发错人**：中心库去重只能覆盖程序历史，账号手动聊过的旧会话仍可能在列表下方；旧实现当前屏找不到目标就连续 2 次后跳过，不滚动消息列表，且发送前对象校验读不到昵称时放行，有误发风险。修复：消息列表按昵称查找时最多向下滚动 3 页继续找，始终不盲点第一行；从消息列表进入的会话采用严格校验，必须读到匹配昵称才发送，读不到/数字抖音号/超时一律 `failed_skipped`，主页直进 dm 仍保持放行。
  教训：历史会话顺序不可假设；宁可跳过也不要在对象不明时发送
  涉及：`core/douyin_worker.py`(_verify_dm_recipient/_action_send_dm/_detect_dm_inbox_arr) `tests/test_douyin_worker.py`(新增/更新 3 例，全量 115 passed)
- **[私信] 消息列表搜索框按昵称查找历史会话**：老账号历史会话可能排在第几十行，仅滚动 3 页仍可能够不到。修复：`_detect_dm_inbox_search_arr` 定位搜索条；可见列表等待后仍找不到目标时，点击搜索框输入目标昵称并 VLM 定位结果行，命中才打开；搜索无结果时 `command/ctrl+A + Backspace` 清空搜索词，再回退滚动 3 页，避免污染下一轮列表。
  涉及：`core/douyin_worker.py`(_detect_dm_inbox_bar_arr/_detect_dm_inbox_search_arr/_clear_inbox_search/_action_send_dm) `tests/test_douyin_worker.py`(新增 2 例、更新 3 例，全量 117 passed)
- **[评论] 展开回复后 VLM 头像坐标漂移导致漏点**：旧逻辑把 VLM 的 `avatar_center` 与像素头像列做最近邻配对，偏差超过 `max(90,0.12h)` 就跳过；从机实测展开后 VLM 仍返回偏上坐标，「He越越/辰辰」偏差 223~456px 被漏点。修复：改为「像素定坐标 + 编号认名」——像素检测头像后在右上角画红色编号，VLM 只返回 `编号→昵称`，程序按对应像素圆心点击，不再对编号结果做容差过滤；编号识别失败时回退旧坐标识别。
  教训：坐标以像素检测为准，VLM 只做语义认名，避免用不可靠坐标反过来筛选确定性坐标
  涉及：`core/vlm.py`(_PROMPT_DOUYIN_NUMBERED_AVATARS/recognize_numbered_avatars) `core/douyin_worker.py`(_annotate_comment_avatars/_numbered_avatar_comments/_action_pick_commenter) `tests/test_douyin_worker.py`(新增 3 例，全量 120 passed)
- **[评论] 假展开链接抢占 links[0] 导致真链接永远排不到**：从机实测 `_detect_comment_expand_links_arr` 检出 `(2470,529)` 假链接（上一条回复操作行灰字）与 `(2443,1023)/(2443,1316)` 两个真链接；旧 `_try_expand_replies` 固定点 `links[0]`，点完无变化就结束展开并滚动，真链接永远没机会。修复：文字区域高度限制 10~36px，并按 X 列聚类，存在 ≥2 个同列链接时剔除偏离 >25px 的孤立候选；同屏点击无效的链接按头像列记入 `_failed_expand_ys`，后续轮跳过并继续尝试同屏下一个候选，滚动/误点纠正时清空。
  教训：确定性像素候选必须允许「失败后试下一个」，不能让一个误检点死锁整屏展开
  涉及：`core/douyin_worker.py`(_detect_comment_expand_links_arr/_try_expand_replies/_scroll_comments) `tests/test_douyin_worker.py`(新增 2 例，全量 122 passed)
- **[适配] 主页+消息列表并排导致私信按钮左移、15 步无进展停止**：从机实测消息列表已打开但主页按钮被压到左侧，旧代码固定按整屏右半区找「私信」按钮，反复报未找到并触发 15 步熔断。改为动态锚点：以消息搜索条左边界为并排面板锚点收缩主页可用区域，主页按钮检测与 VLM 裁剪/结果校验均限制在该动态区域；若灰块左侧紧贴同高红色「关注」按钮则识别为主页私信按钮而非搜索条；「主页+消息列表并排」判为 `dm_inbox` 复合状态，直接进入会话查找，不再重复点主页私信按钮。
  教训：布局状态变化要靠锚点与复合状态识别，不能每出现一种屏幕/布局就改一次固定比例阈值
  涉及：`core/douyin_worker.py`(_profile_area_right/_profile_top_action_bounds/_detect_profile_dm_button_arr/_has_profile_action_pair_arr/_classify_pixel_state_arr/_action_on_profile) `tests/test_douyin_worker.py`(新增 1 例，全量 123 passed)
- **[评论] 自评/同屏同用户重复评论未去重**：截图里主评论与两条回复均为「泡泡计划」且头像一致，旧逻辑只按数据库已发送记录去重，会连续点击自己。修复：同屏头像按 12x12 缩略图比对（相同头像归组），编号映射同时统计归一化昵称重复次数并识别 VLM `is_author`；重复头像/重复昵称/作者自评全部标记跳过，记 `duplicate_skipped` 与决策日志，不点击。
  涉及：`core/vlm.py`(_PROMPT_DOUYIN_NUMBERED_AVATARS) `core/douyin_worker.py`(_avatar_signature/_duplicate_avatar_indices/_numbered_avatar_comments/_action_pick_commenter) `tests/test_douyin_worker.py`(新增 2 例，全量 125 passed)
- **[私信] 严格对象校验误拦与同一用户重复发送**：演示日志显示 3 个用户已进私信却不发——「广深➕格泰主理人50➕」面板昵称被截断成「广深➕格泰...」，另两位 VLM 未读到昵称，均被旧严格校验误拦；同时同一用户因状态/pending_user 复用重复发送 3 次。修复：面板昵称支持省略号前缀匹配；未读到昵称或数字抖音号时，因会话行已按目标昵称定位直接放行，仅明确读到不同昵称才拦截；发送前增加内存+数据库最后一道去重，避免重复发送。
  涉及：`core/douyin_worker.py`(_panel_name_matches_target/_verify_dm_recipient/_action_send_dm) `tests/test_douyin_worker.py`(更新/新增 3 例，全量 127 passed)
- **[搜索] 大屏多列搜索结果误点后面卡片、首视频迟迟打不开**：旧 `_detect_search_first_video_arr` 用左上角 5x5 估背景，窗口圆角黑边 `[0,0,0]` 让深色占位卡也被当成封面，实测返回第三张卡 `(1436,644)`；VLM 兜底裁剪仅到 0.50h，又把第一张高卡片中心 `(539,916)` 判为越界。修复：改用左侧 1.5% 深色留白作为背景锚点，只接受横坐标 ≤0.35w 的最左连续块；VLM 左侧裁剪扩大到 `(0.0,0.10,0.40,0.72)`。大屏真实截图现命中第一张封面 `(317,644)`。
  涉及：`core/douyin_worker.py`(_detect_search_first_video_arr/_vlm_find_search_first_video) `tests/test_douyin_worker.py`(新增 2 例，全量 129 passed)
- **[搜索] 编号卡片 + 动态卡片边界替代比例先验**：上一条的「左侧 1.5% 取背景、前 35% 限制首卡」仍属于布局先验，不是真正适配。改为从当前截图自适应估计页面深色背景、按第一行内容带与竖向间隙动态切出所有候选卡片矩形，画红圈编号后由 VLM 语义选出「第一行最左侧第一个真实视频」；点击坐标取该卡片像素中心，失效时排除该候选再试。VLM 兜底改为整图定位仅校验搜索页范围。大屏真实截图检出 3 张候选卡，首卡中心 `(320,724)`。
  涉及：`core/vlm.py`(_PROMPT_DOUYIN_SEARCH_NUMBERED_CARDS/recognize_numbered_search_card) `core/douyin_worker.py`(_detect_search_cards_arr/_annotate_search_cards/_locate_first_search_video/_search_and_open_video) `tests/test_douyin_worker.py`(新增 3 例、更新 1 例，全量 132 passed)
- **[私信] 符号/表情昵称的对象校验增强**：原昵称归一化会删掉符号表情，纯符号昵称无法比对。新增原始字符串「有效连续公共片段」（≥4 字符且含汉字/字母/数字，或 ≥3 字符含 2 个有效字），避免 `✨✨✨✨` 这类通用符号撞名；点评论头像时保存头像缩略图特征，文本不一致但与私信会话/面板头像高度相似时按同一用户放行，文本与头像均不一致才拦截。
  涉及：`core/douyin_worker.py`(_effective_common_run/_panel_name_matches_target/_pending_avatar_matches/_verify_dm_recipient/_action_pick_commenter) `tests/test_douyin_worker.py`(新增 2 例，全量 134 passed)
- **[适配] 右侧面板左边界与操作栏列动态化**：评论/私信面板仍固定从 `0.70w` 裁剪、右侧操作栏固定在 `0.90~0.99w`，并排面板或新图标出现时会漏检。改为动态锚点：消息搜索条在右半区自适应定位，或按暗面板亮度跃降找面板左边界；右侧操作栏按成列亮色图标 x 聚类动态定位；所有评论/私信裁剪、VLM 复核区域与评论图标检测均改用动态边界，找不到明确边界才回退默认比例。
  涉及：`core/douyin_worker.py`(_right_panel_left_x/_panel_crop_ratio/_panel_arr/_crop_right_panel/_detect_feed_action_column/_detect_feed_comment_icon_arr/_detect_dm_inbox_bar_arr/_action_pick_commenter/_action_open_comments/_action_send_dm/_try_expand_replies) `tests/test_douyin_worker.py`(新增 2 例，全量 136 passed)
- **[视频] 去掉进评论区前暂停视频**：按新要求删除 `_pause_video_if_playing` 两处调用、左下角播放/暂停像素识别与 VLM `detect_douyin_play_state`，打开评论区/识别评论时不再点暂停；保留 `_disable_autoplay_if_on` 关闭红色「连播」以免自动轮播切走当前视频。
  涉及：`core/douyin_worker.py`(_action_open_comments/_action_pick_commenter) `core/vlm.py` `tests/test_douyin_worker.py`(更新 3 例，全量 135 passed)
- **[前端] 新增「从当前视频开始」快捷启动**：控制台和总览页增加按钮，点击时仅把本次 `keywordOverride` 置空（不改后台默认搜索配置），走原启动确认流程并传 `search_keyword: ""`，跳过首页搜索直接从当前视频详情页点评论开始；适用于已在视频页或评论区演示。
  涉及：`frontend/src/views/Monitor.vue` `frontend/src/views/Dashboard.vue`
- **[配置] 搜索关键词初始置空**：后端 `default.yaml` 与 `_DEFAULT_DOUYIN_CONFIG`、前端 `stores/config.ts` 及 Monitor/Dashboard fallback 均不再预填「单身奶爸」，启动后默认从当前视频页直接点评论开始；需要搜索时再手动输入关键词。配置页 placeholder 改为「留空则不检索」。
  涉及：`backend/config/default.yaml` `backend/app/core/douyin_worker.py` `frontend/src/stores/config.ts` `frontend/src/views/Monitor.vue` `frontend/src/views/Dashboard.vue` `frontend/src/views/Config.vue`
- **[脚本] macOS 双击启动辅助脚本**：新增 `start_backend_mac.command`、`start_frontend_mac.command`，供桌面「启动抖音截流服务.command」通过 `open` 各自打开独立终端常驻运行；前端固定使用 Homebrew Node，后端沿用 `.env.local`。避免 `nohup` 在同组进程回收时退出。
- **[筛选] 视频标题 + #话题前置关键词筛选**：新增独立配置 `video_keywords` / `video_exclude_keywords` / `video_match_mode`（any/all，留空不过滤）。进入 `feed` 打开评论区前，用 VLM 整图实时识别左下角标题与 #话题（不写死坐标、不裁剪固定区域）；不符合包含/排除条件时**不打开评论区**，按当前窗口矩形滑到下一条视频。识别失败按不过滤放行避免网络卡死。配置页新增「视频标题 / 话题前置筛选」编辑区。
  涉及：`core/vlm.py`(_PROMPT_DOUYIN_VIDEO_CAPTION/recognize_video_caption) `core/douyin_worker.py`(_video_caption_match/_passes_video_caption_filter/_skip_video_by_caption/_scroll_feed_to_next_video/_run_real_iteration) `backend/config/default.yaml` `frontend/src/views/Config.vue` `frontend/src/stores/config.ts` `frontend/src/api/types.ts` `tests/test_douyin_worker.py`(新增 2 例，全量 137 passed)
- **[视频] 无右侧评论按钮的直播/特殊视频直接跳过**：直播或横屏画面没有右侧评论操作列，旧逻辑单个灰色主页私信按钮会把直播误判成 `profile` 并乱点。修复：主页灰按钮单独判 `profile` 时必须同时存在左上角返回箭头；像素未命中且 VLM 判为 `feed/other/live` 时，若动态操作栏未检出评论气泡，则不点任何控件，直接滑到下一条视频（不影响「发布日期返回主页」流程）。
  涉及：`core/douyin_worker.py`(_classify_pixel_state_arr/_skip_current_video/_skip_video_without_comments/_run_real_iteration) `tests/test_douyin_worker.py`(新增 1 例，全量 138 passed)
- **[筛选] 左下角广告视频前置跳过**：扩展视频标题 VLM 识别，依据左下角作者旁「广告」标识与橙色行动按钮推广卡片（如「测一测」「立即下载」）返回 `is_ad/ad_reason`，不写死坐标；打开评论区前命中广告则直接滑到下一条，记「`<广告视频>`」决策。真实广告截图实测命中，全量 140 passed。
  涉及：`core/vlm.py`(_PROMPT_DOUYIN_VIDEO_CAPTION/recognize_video_caption) `core/douyin_worker.py`(_passes_video_caption_filter/_skip_video_by_caption) `tests/test_douyin_worker.py`(新增 2 例)
- **[筛选] 评论意向/排除关键词加入 LLM 语义匹配**：新增 `intent_semantic_match`（默认开启，配置页可关闭）。字面命中优先；字面未命中或需要语义排除复核时调用 VLM 判断语义相近（如「哪儿能入手」≈「怎么买」），排除词语义命中直接跳过，结果按评论文本缓存最多 200 条避免重复请求；VLM 失败回退字面结果。真实语义实测命中，全量 142 passed。
  涉及：`core/vlm.py`(_PROMPT_DOUYIN_INTENT_MATCH/match_comment_intent) `core/douyin_worker.py`(_comment_intent_match) `backend/config/default.yaml` `frontend/src/views/Config.vue` `frontend/src/stores/config.ts` `frontend/src/api/types.ts` `tests/test_douyin_worker.py`(新增 2 例)

## v3.3.26 (2026-08-27)

- **[投递] 假投递根治（点击被抢却记成功）**：用户点「停止」后手在鼠标上 → SetCursorPos 后 0.2s 等待窗口内鼠标被拖走 → 点击落空但记录成功。修复：按下前守卫拉回 + 点击后落点校验(delta>30px 重试) + 失败记 click_failed。
  教训：投递成功的唯一判据是「立即沟通点击落点正确」，click 返回值必须接收
  涉及：`action.py` `worker.py` `tests/test_click_guard.py`（新增）
- **[投递] 删除 OCR 按钮验证（设计哲学落地）**：每职位 2~4 秒的「立即沟通/继续沟通」文本验证被物理删除，缓存坐标闭眼点。幽灵职位由点击后 is_on_chat_page 检测兜底。
  教训：坐标=免判断，兜底=监听器+点击后检测。禁止复活（测试有 hasattr 断言）
  涉及：`worker.py`（删 _verify_communicate_button/_capture_button_region）
- **[悬浮窗] current_plan 拟投列表**：识别完成立即列出本轮拟投名单（每家一行），投递过程实时更新状态 pending→applying→applied/skipped/failed。
  教训：用户中止任务是因为「点了卡片后悬浮窗 4 秒零反馈」，不是流程卡死
  涉及：`worker.py`(_set_plan/_update_plan) `stores/task.ts` `TerminalProgress.vue` `tests/test_plan.py`（新增）
- **[悬浮窗] 投递全程 STEP 反馈**：点卡片(带坐标)→点立即沟通→成功/跳过，每步推 current_step。
- **[工程] 设计哲学 skill + changelog-first skill**：`.trae/skills/` 下新增投递流程设计哲学（坐标=免判断/兜底机制/灵魂三问）和改动档案技能；本 changelog 即其后建。
- **[工程] 打包 skill**：`boss-auto-packaging` 固化打包全流程（版本号→前端build→PyInstaller→Inno→verify_pkg验证→归档），含三个路径坑（spec在build非backend、ISCC在用户目录、verify须递归tuple）。

## v3.3.25 (2026-08-27)

- **[城市] 广州海珠区被误杀(reason=city)**：VLM 输出格式不稳定（`广州·海珠区`/`广州海珠区`/`广州·天河区·石碑`），按 `·` 切分失败把整串当市名。修复：市名前缀匹配 + 区子串容错。
  教训：VLM 输出格式必须做容错，结构化切分是脆弱的
  涉及：`filter.py:111-159`
- **[投递] no_position 误杀（半卡误差）**：VLM 坐标偏半张卡落在两卡中心正中间，超容差被判幻觉。修复：网格范围内就近吸附继续投，网格范围外才判真幻觉。
  涉及：`worker.py:1686-1703`
- **[悬浮窗] 时序修正**：删掉投递前冗余的「要投某某公司」单条消息，保留识别后整轮名单。

## v3.3.24 (2026-08-27)

- **[坐标] 幻影卡错位（识别晔生科技点到易唐信）**：像素网格检出 6 张卡但 VLM 只识别 5 个职位（首卡为相位巧合幻影），位置索引对齐整体错位一位。修复：Y 坐标匹配——按 VLM card_center 就近匹配网格卡，幻影卡匹配不到职位永不被点。
  涉及：`worker.py` `vlm.py`（prompt 加回 card_center）`tests/test_y_match.py`（新增）
- **[日志] 埋点 action_trace.log**：独立文件记录每次点击的 target/actual/delta、Y匹配、坐标计算。排查坐标 bug 的证据链。
  涉及：`action.py` `logger.py` `worker.py` `tests/test_trace_log.py`（新增）
- **[悬浮窗] 识别后预览名单**（后被 v3.3.26 的 current_plan 机制取代增强）。

## v3.3.23 (2026-08-26)

- **[版本] 版本号冻结**：打包后配置只在首次运行复制到用户目录，之后永远读旧副本。修复：版本号从构建资源(_MEIPASS)读取。
- **[功能] 猎头/代招投递开关**：VLM 识别 recruiter_type（识别不到一律 direct 防误杀）。
- **[功能] 期望城市省→市→区级联**：element-china-area-data 的 pcaTextArr（regionData 的 value 是区划代码不能用）。
- **[前端] 配置页重构**：折叠抽屉 + el-menu-item-group 分组 + 常用城市快捷标签 + 区级「不限」+ 薪资纯输入框(留空=不限)。
  教训：二级导航用官方 el-sub-menu，自创 sticky 侧栏被痛批
- **[安装包] Inno Setup 安装前自动 taskkill**（默认的 Restart Manager 只弹窗建议，不可靠）。

## v3.3.22 (2026-08-26)

- **[投递] 地址栏实时监听器**：后台守护线程轮询地址栏 URL，非 jobs 页立即触发恢复（此前只靠主循环截图前强校验，跳错页后会连续空滚动）。
- **[投递] 点击后 chat 页检测**：UIAutomation 读地址栏（ValuePattern.Current.Value），比 VLM 快且准。

## v3.3.19~3.3.20 (2026-08-26)

- **[数据库] 时区 8 小时偏移**：SQLite 的 CURRENT_TIMESTAMP 是 UTC，显示差 8 小时。修复：显式写本地时间 + 历史记录迁移。
- **[截图] 多屏截图全黑**：ImageGrab.grab(bbox=...) 只截主屏。修复：all_screens=True 抓虚拟屏再裁剪 + 全黑防御。
  教训：凡 bbox 截图必须 all_screens=True（详见 project_memory）
- **[投递] no_position 缺 score_result 参数**。

## v3.3.18 (2026-08-26)

- **[投递] 详情切换验证误杀**：灰度降采样图与上一职位面板比对，不同职位 MAD 值相似（0.07~2.8 < 阈值3.0）被误判点击失败。修复：点击前后自比对（显著变化像素≥0.5%）。
  教训：不要拿两个不同事物的低维统计量做区分

## 历史稳定教训（跨版本）

- **[投递] Boss 120 次投递后弹提示框**：点「好」后才弹「留在此页」卡片，两步弹窗。
- **[投递] 每日上限 150 次是总量**，非单次。
- **[模型] qwen3-vl thinking 模式**：content 为空要回落 thinking 字段，加 think:false。
- **[模型] VLM 输出 markdown 包裹 JSON**：解析需容错（纯JSON/markdown/前后空白/无效四种）。
- **[运行] uvicorn --reload 在本环境改文件即崩**：开发期禁用。
- **[终端] trae 内置终端沙箱**：pip 写 E 盘被拒，用外部 PowerShell。
- **[前端] Vite proxy 双栈 ECONNREFUSED**：改用后端 CORS + axios 直连。
- **[架构] koa-connect 包装 Express 中间件 ctx 泄漏**：必须原生 Koa 重写。

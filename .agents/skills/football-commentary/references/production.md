# 制作与命令

以下命令从技能根目录举例。实际运行时使用绝对脚本路径，在当前项目的 work 下创建独立任务目录，交付文件放 outputs。需要 Python 3.10+、FFmpeg、FFprobe、NumPy、OpenCV、Pillow 和中文字体。可选在线配音依赖 edge-tts。缺包时优先使用项目独立环境。技能包不携带媒体、凭据或依赖。

## 检查与标记

```text
python scripts/inspect_clip.py "input.mp4" "work/clip01"
python scripts/inspect_clip.py "input.mp4" "work/clip01/close" --frames 180 200 --count 21
```

首次使用空目录。source.json 给出尺寸、帧率、音轨与起始时间。pts.txt 每行是对应帧相对首张画面的秒数。frames.jpg 是索引图，不能代替完整观看。若有声音，original.wav 供听审。核对源音视频流起点差；有多条音轨时另选需要的流。帧数大或可变帧率时检查跳转是否精确，必要时从头顺序解码。每个连续机位独立跟踪，长片先截取经确认片段并记录时间偏移。

## 编辑 plan.json

[示例](example.json) 是神龙队片段的 7.7 秒试跑配置，只适用于那条原片，换片请用检查脚本生成的新方案。示例的两句旁白需另行提供或生成。默认 16:9，其他版式在项目内复制并改渲染脚本。

- title、player_label、timer_label 为屏幕文字。width 用 1280 或 1920，fps 为输出帧率。font 可指定本机中文字体文件。
- segments 每项为 [成片起秒,成片止秒,源首帧,源末帧]，成片区间前闭后开，从 0 连续排列。两帧相同即定格。复盘可重复选用源帧。每段在源 PTS 内线性映射，选最近的实际原帧，不生成插帧。
- player 与 ball 每项为 [源帧,x,y]，在原始解码图上按帧递增。球员点取脚下中心，球取球心。用首尾点控制显示范围。每 4–8 帧复核，急转、触球或遮挡处逐帧加点。trail 为尾迹长度（源帧），trail_reset 列出重新起线的源帧。label_until 让号码牌提前消失，label_offset 调整垂直间距。长时间遮挡需手动隐藏轨迹或拆段。
- timer 是两次事件的源帧 [f0,f1]，events 每项为 [源帧,名称]。hud 每项为 [成片起秒,止秒,文字]，可按阶段变更。title_xy、timer_xy、hud_xy 为 1280×720 设计坐标下的中心点。
- cues 为成片时间的字幕与配音。每项有 start、end（秒）、text 原稿。可选 audio 指向任务目录内的成品句音频，或提供 voice-000.mp3 起按顺序递增的文件。speak 可做同音修正。rate 和 pitch 仅供在线合成。subtitle_only 为 true 时不额外配音。修改台词后使用新文件名或新目录，避免沿用旧音频。
- effects 每项为 [成片秒,类型或音频路径]，支持 kick、sweep、ping。bed 指向与成片等长且已按剪辑表变速对齐的原声或氛围底轨。原有声音需先提取对应区间，用 atrim、asetpts、atempo 和短淡入淡出对齐，定格处可延续环境声，避免重复拉长击球瞬态。仅当用户要求去原声时设 omit_original 为 true。无音轨可用合成氛围或只用解说音效。
- card_start 为总结卡出现的成片秒数，metrics 每项为 [指标名,显示值,计算依据和可信度]，前六项上屏，全部写入报告。notes 记录限制和补充说明。时间以外的指标要在填写前独立计算，脚本不会自动标定球场。

## 执行与复核

```text
python scripts/track.py "work/clip01"
python scripts/mix.py "work/clip01"
python scripts/render.py "work/clip01" "outputs/highlight.mp4"
ffprobe -v error -show_entries stream=codec_name,width,height,duration,nb_frames,r_frame_rate -of compact "outputs/highlight.mp4"
ffmpeg -v error -xerror -i "outputs/highlight.mp4" -f null -
```

没有跟踪点时跳过 track。检查 interpolated.json 的回退帧，增补锚点后重新跟踪。镜头切换、剧烈变焦和草地重复纹理可使背景单应性失效。渲染后放大检查球心、脚下和门线，必要时改项目副本。不要跨镜头连接轨迹。

优先使用已授权的中文配音能力或用户提供的配音。允许联网合成且已安装依赖时可用 `python scripts/mix.py "work/clip01" --online-voice zh-CN-YunjianNeural` 替代普通混音命令，仅提交缺失句子的文本。离线任务不使用该参数。可直接提供等长 mix.wav 跳过混音。逐句听审声调、语气词与人名。超时先调节镜头停留或重配该句，勿截字。渲染目标使用新文件名，并预留同名 .md 报告路径。

## 数据和进阶画面

两次事件差为 pts[f1] − pts[f0]。分别浮动判读端点重算范围。确认球场尺寸、镜头畸变、同一平面四个以上已知参照点后才做地面单应标定；拿其他标线核验。空中球不能直接套地面投影。用一秒滑窗最大位移乘 3.6 表示峰值一秒均速，避免用单帧尖峰。射门均速需说明距离是投影还是空间路径。缺参照时保留时间与定性方位。

需要双视图、动态速度或更复杂遮罩时，按本次坐标在项目副本扩展 render.py。进攻方正面图统一以面朝球门为准；向左进攻时，俯视图上方对应进攻方右侧，向右则相反。对照门柱核查落点，标明示意图。交付前抽看开头、交错跟踪、触球、进球或扑救、复盘、结尾，并听成片。检查说明数据与字幕、图层一致。


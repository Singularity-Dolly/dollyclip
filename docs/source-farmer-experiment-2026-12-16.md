# Dolly Clip source-farmer component experiment

## Result

The experiment tested four existing projects as potential components of a Dolly Clip source farmer. None met the integration gate for the requested workflow, which discovers actual viral videos and turns them into Dolly-branded short clips without publishing.

Dolly Clip remained the strongest clip engine. AutoClip's current pipeline showed useful subject tracking, but it produced longer, less concise clips and every reviewed AutoClip output lost its intended title and subtitle overlay through a render fallback. MoneyPrinterTurbo generated coherent topic scripts, although its footage montage repeatedly mismatched the narration. TrendRadar supplied hot topics without resolving them to video sources. The TikTok service exposed a good adapter surface but could not complete an unattended lookup without an imported signed-in TikTok identity.

## Method

The run used Dolly Clip commit `3031167f` and six public videos across AI and technology, business and creator economy, and internet culture and gaming. Each category supplied one long video and one public TikTok video.

| Category | Long source | Observed performance | Short source | Observed performance |
|---|---|---:|---|---:|
| AI and technology | IBM Technology, `zt0JA5rxdfM` | 435,200 views, 15.01 times the recent channel median | `@miragetechhub`, `7685031897658969376` | 7.9M views |
| Business and creator economy | Katie Steckly, `KUq7JzfnL9M` | 561,161 views, 9.84 times the recent channel median | `@samspov_1`, `7652514264162274573` | 17.5M views |
| Internet culture and gaming | Drew Joiner, `aNcD5AG6J0Y` | 143,010 views, 1.68 times the recent channel median | `@katiemccuistion`, `7623960213653032222` | 134.6M views |

Channel medians came from the ten most recent public videos available for each long-form channel at collection time. TikTok counts are the public counts reported in video metadata or the owner's profile extraction.

Dolly received all six files through its private upload API. Every render task used highlights, balanced processing, vertical output, automatic clip length, captions, and the current Dolly watermark and end screen. No social publishing endpoint was called.

AutoClip used its current `produce` pipeline with a local file, matching SRT, YouTube Shorts platform settings, podcast portrait layout, and its classic template. The test used `google/gemini-2.5-flash-lite` through OpenRouter because the equivalent `qwen/qwen3.8-omni-flash` production attempt stopped progressing after its first model response. The environment also needed `opencv-python-headless` and an FFmpeg build containing `subtitles`, `drawtext`, and `libass`. Even with those dependencies, every completed output emitted the same fallback warning and dropped its title and subtitle overlay.

MoneyPrinterTurbo received the same three topics and generated one short for each. It used `qwen/qwen3.8-omni-flash` through OpenRouter. No Pexels key was configured, so its generated script and synthetic voiceover were rendered over the six local experiment sources as supplied stock footage. This exposed the shot-selection and caption-compositing behavior directly.

Two multimodal judges evaluated randomized contact sheets with the clip transcript or script. The judges used `qwen/qwen3.8-omni-flash` and `google/gemini-2.5-flash-lite`. Neither judge saw the engine name. A small persistent brand watermark and required end card were excluded from the editorial score. The editorial rubric covered hook and opening (`20`), context and payoff (`25`), relevance and factual grounding (`15`), framing and visual composition (`15`), and captions (`15`). Deterministic FFmpeg checks supplied the remaining `10` technical points for resolution, orientation, audio presence, loudness, black frames, and freezes.

## Component results

### TrendRadar

TrendRadar collected `249` entries from all `11` configured hot-list sources in `26.8` seconds with no provider cost. Its video-platform sources supplied `60` entries from Douyin and Bilibili. Among the top ten video-platform entries, six were useful potential explainer or entertainment subjects and four were conventional news or public-affairs subjects.

TrendRadar returned `0` direct video URLs. The Bilibili entries linked to keyword-search pages. The matched keywords covered only `6` of the `60` video-platform entries. It also stores current rankings and topic titles, so it does not provide the video identity, creator baseline, duration, or media access Dolly needs.

**Decision: reference only.** It could be an optional topic-signal adapter for Chinese video platforms when paired with a separate source resolver. Installing it as the farmer would still leave the main video discovery and harvesting work unfinished. Its GPL-3.0 license also favors an isolated service if it is ever used.

### Douyin_TikTok_Download_API

The service started cleanly with PostgreSQL, Redis, API, worker, MCP, and a generated experiment API key.

Three core unattended calls failed with the blank deployment:

| Operation | Result |
|---|---|
| TikTok post search | HTTP 503, `IDENTITY_LOGIN_REQUIRED` |
| TikTok trending board | HTTP 400, unsupported for TikTok, supported for Douyin |
| Public TikTok post lookup | HTTP 503, `IDENTITY_POOL_EXHAUSTED` after a 10-second wait |

The public media files downloaded successfully through direct `yt-dlp`, which confirms the selected videos and URLs were valid. That success belongs to the control downloader rather than this service. The project documents that TikTok search requires an imported signed-in identity, and its optional browser profile was outside the default deployment.

**Decision: adapter candidate only.** With a dedicated owner-supplied TikTok identity, its REST, MCP, download, and PostgreSQL surfaces could support a TikTok source adapter. The unattended setup did not meet the reliability gate. A fallback source resolver and identity-health monitoring would be required.

### AutoClip

AutoClip completed all six source jobs and rendered `30` complete outputs. Ten additional outputs remained in its on-demand state. All `9` reviewed outputs carried the fallback warning that removed the intended title and subtitle overlay.

| Measure | AutoClip | Dolly Clip |
|---|---:|---:|
| Reviewed top clips | 9 | 11 |
| Mean quality score | 69.80 | 78.73 |
| Median quality score | 69.00 | 80.00 |
| Mean editorial score out of 90 | 60.17 | 68.73 |
| Mean technical score out of 100 | 96.28 | 100.00 |
| Mean hook score out of 20 | 12.17 | 14.59 |
| Mean context and payoff out of 25 | 18.28 | 18.86 |
| Mean framing score out of 15 | 10.06 | 10.41 |
| Mean caption score out of 15 | 6.17 | 11.27 |
| Reviewed clips with render fallback warnings | 9 of 9 | 0 of 11 |

Dolly scored higher on five of six same-source comparisons. AutoClip scored `1.75` points higher on the two-minute restaurant TikTok, where its long subject-focused cut retained more of the source action. On long-form videos, AutoClip averaged `6.75` to `16.15` points below Dolly. AutoClip commonly emitted `19` to `116` second clips that covered broad chapters, while Dolly selected shorter `20` to `56` second moments with hook titles.

AutoClip's active processing time was `422`, `560`, and `463` seconds for the three long sources. Dolly completed the same sources in `209`, `197`, and `374` seconds. AutoClip produced more clips, so its time per output varied, although its top-selected clips did not beat Dolly's quality. Its subject tracking is the most useful transferable technique. The measured framing score did not show an advantage over Dolly in this cohort.

**Decision: reference only for now.** AutoClip completed 30 outputs and its subject tracking is useful. All nine reviewed outputs lost their intended title and subtitle overlay, and Dolly scored higher on five of six same-source comparisons. Those measured failures block a renderer replacement.

### MoneyPrinterTurbo

MoneyPrinterTurbo completed all three videos without render warnings. Its OpenRouter script generation was fast, coherent, and relevant to each requested topic. Its generated videos contained visually clean portrait renders and audible voiceovers.

The script and visuals did not maintain a source relationship. The robot-barber video cut from the barber footage to an unrelated restaurant and the Artemis launch. The local-business video mixed a restaurant, a barber shop, flight footage, and a rocket launch. Existing source text remained on screen while new narration captions were drawn over it. The scripts also made broad platform claims without evidence from the experiment's source videos.

| Measure | MoneyPrinterTurbo |
|---|---:|
| Completed videos | 3 of 3 |
| Mean quality score | 61.83 |
| Mean editorial score out of 90 | 51.83 |
| Mean framing score out of 15 | 7.67 |
| Mean caption score out of 15 | 7.50 |
| Solo render time for the first 40-second short | 107.5 seconds |

**Decision: reject for clip farming.** It does not consume a selected source video as its editing subject and cannot preserve Dolly's source-driven editorial relationship. Its script generation could be used separately as an optional synthetic-idea prompt, although the measured scripts were generic enough that this does not justify an integration.

## Decision basis

No composite score is reported. The weights once used here were editorial judgments rather than measured quantities. Each decision now rests on observed output from this experiment and a stated role requirement.

| Project | Tested role | Observed evidence | Decision |
|---|---|---|---|
| TrendRadar | Trend-signal provider | `249` entries, `0` direct video URLs, `6` of the top ten video-platform entries useful as subjects | Reference only as an optional topic signal. It needs a separate video resolver before Dolly can use it. |
| Douyin_TikTok_Download_API | TikTok source adapter | `0` successful unattended search, trending, or public-post lookups. All three control downloads succeeded through direct `yt-dlp`. | Adapter candidate pending a retest with an owner-supplied TikTok identity. |
| AutoClip | Source-to-clip engine | `30` completed outputs, `9` reviewed, mean quality `69.80` against Dolly's `78.73`. All `9` reviewed outputs had the caption and title fallback warning. | Reference only until the packaging failure is fixed and the comparison is repeated. |
| MoneyPrinterTurbo | Topic-to-generated-video pipeline | `3` of `3` videos rendered, mean quality `61.83`. Its stock montage did not preserve a relationship to the requested source. | Reject for clip farming. It is a separate topic-to-video generator. |
| Dolly Clip baseline | Source-to-clip engine | `6` of `6` tasks completed, `22` clips rendered, reviewed-top mean `78.73`, deterministic technical score `100.00`. | Keep as the production baseline. |

Dolly's weakest measured case was the 25-second Artemis TikTok, which contains music and no usable narration. Dolly and AutoClip both fell back to processing the whole clip. A future farmer should route no-dialogue visual sources through a visual-event selector rather than the transcript-only highlight path.

## Recommendation

Keep the custom farmer layer described in the deployment plan. Existing projects are useful as isolated adapters or references, and none removes the need for video-first discovery, numeric ranking, source eligibility, durable creative-brief state, capacity-aware dispatch, and Dolly API integration.

The immediate discovery design should start from video platforms and creator feeds. YouTube metadata and creator baselines, public TikTok or Twitch/Kick source APIs, and usable trend APIs should supply video IDs and media access. Reddit, RSS, and general web trends can identify emerging narratives, then a resolver must attach them to an actual eligible video before a brief reaches Dolly.

If TikTok identity automation is desired, retry the TikTok API with a dedicated imported account in an isolated queue and add a direct public resolver fallback. AutoClip's face tracking can be evaluated separately on Dolly clips that fail framing review. TrendRadar can remain an optional Chinese hot-topic panel. MoneyPrinterTurbo does not belong in the farmer.

## Cost, reproducibility, and limits

OpenRouter usage after the first AutoClip smoke increased by `$0.98117`, including transcription, render selection, script generation, and judging. The `46` blind judge calls cost `$0.01286` in total. The run stayed under the `$25` experiment ceiling. Exact experiment-wide spend cannot be separated from earlier use of the same daily key.

The cohort has six videos and three categories. The review sampled eight frames per clip and supplied text or transcript context. Audio was checked for loudness, silence, and presence rather than graded for vocal performance. AutoClip used Gemini Flash Lite after Qwen stalled in its production path, so that comparison used different OpenRouter models. The package environment and FFmpeg compatibility findings may differ in AutoClip's published desktop or Docker distribution. TrendRadar received one collection cycle, which measured collection and sourceability but not multi-hour freshness drift. The TikTok API was not tested with an imported authenticated identity.

Raw media, contact sheets, sanitized manifests, blind judgments, technical checks, and logs remain in the private local experiment workspace. No clip was published.

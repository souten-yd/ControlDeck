# 調査: シミュレーション開発の知識（流体・電磁気・モータ制御）

2026-12-12 の調査係 3 人の下書き。一次情報で確かめた度合いを各表に付けている。司令塔が確かめたのは、DFG 円柱 2D-1 の基準値（FeatFlow の公式ページと一致）と、NGSolve/TEAM-problems の MIT ライセンスだけ。そのほかの値・ライセンスは、取り込む前に原文を確かめる。計画は docs/PLAN-sim-knowledge.md。


## 流体・熱流体 シミュレーション検証 目録の下書き（2026-12-12）

凡例: 【確認】=今回ページで読んだ／【未確認】=記憶・二次情報で、一次で確かめていない。
取得（clone・DL）はしていない。ページを読んだだけ。

## ③ ベンチマーク（最重要）  ★＝最初に入れる 5 問

| # | 問題（分野） | 定義の出典 | 基準値の入手先と形 | 比べる量・許容の目安 | 利用条件 | 重さ |
|---|---|---|---|---|---|---|
| 1★ | ポアズイユ流れ・クエット流れ（非圧縮・厳密解） | 教科書の厳密解（Navier-Stokes の定常解 u=G/(2μ)·y(H−y) 等）。出典は③の理論資料（下記①）【未確認:個別 URL】 | 厳密解の式そのもの。誰でも作れる | 速度分布の L2 誤差。格子を細かくして 2 次精度の傾きが出るか（収束次数）。目安: 格子 64 点で相対誤差 1e-3 以下（目安は筆者の推定） | 数式は事実で制約なし | 秒単位 |
| 2★ | Taylor–Green 渦（2D 減衰、厳密解／非圧縮） | 厳密解 u=−cos x sin y e^{−2νt} 等。多くの教科書・論文に載る式【未確認:一次の 1 本】 | 厳密解の式 | 運動エネルギーの減衰が e^{−4νt} になるか、L2 誤差、精度次数 | 式は事実 | 秒〜数十秒 |
| 3★ | 蓋駆動キャビティ（Ghia ら 1982、非圧縮） | Ghia, Ghia, Shin, J. Comput. Phys. 48(3), 387-411, DOI 10.1016/0021-9991(82)90058-4【確認:書誌】。Re=100〜10000、渦度・流れ関数の定式化 | 論文の表（中心線 u, v の数表、Re 100/400/1000/3200/5000/7500/10000）。誰でも読めるが ScienceDirect は自動取得で 403（有料誌）。数表の転記が GitHub gist 等にある（二次・転記誤りの恐れ。原典と突き合わせること）【確認:gist の存在のみ】。補強: Botella–Peyret 1998 の高精度解【未確認】 | 鉛直・水平の中心線の u(y), v(x) を表の点で補間して比較。Re=100 なら最大差 1% 以内が一般的な目安【未確認:目安】 | 論文の数値は事実として使える見込みだが、表の転記ファイルは転記者の権利が不明。数値を自分で打ち直して持つのが安全 | Re=100 は ノートPCで秒、Re=1000 で 129²〜257² 格子 数分 |
| 4★ | DFG 円柱まわり 2D-1（定常 Re=20、Schäfer–Turek 1996） | Schäfer & Turek, "Benchmark Computations of Laminar Flow Around a Cylinder", Notes on Numerical Fluid Mechanics 52, 1996。FeatFlow の公開ページ https://wwwold.mathematik.tu-dortmund.de/~featflow/en/benchmarks/cfdbenchmarking/flow/dfg_benchmark1_re20.html 【確認】: 2.2×0.41 の管、円柱 r=0.05 中心(0.2,0.2)、ν=0.001、ρ=1、放物線流入 最大 0.3、出口は do-nothing | 同ページに数値あり【確認】: C_D=5.57953523384, C_L=0.010618948146, Δp(0.15,0.2)−(0.25,0.2)=0.11752016697（高次スペクトル法 Nabh 2008 の値） | 抗力・揚力係数・圧力差。文献では C_D は 1% 以内、Δp も 1% 程度で合わせるのが普通【未確認:目安】。元論文の許容区間（下限・上限）はページに無い | ページに利用条件の明記なし【確認】。数値は事実として使えるが再配布の条件は未確認 | 格子 10 万セル前後。ノートPCで数分（FV/FEM）。渦格子ボルツマンなら格子 数百×数十で秒〜分 |
| 5★ | DFG 円柱 2D-2（非定常 Re=100、渦放出） | 同上。…dfg_benchmark2_re100.html 【確認】: 放物線流入 最大 1.5、平均 1.0、25〜30 秒の 1 周期（1/f≈0.33）で測る | 同ページ【確認】（旧結果・level 6）: C_D 平均 3.1884（min 3.1569/max 3.2200）、C_L 振幅 2.008（min −1.0206/max 0.9859）、St=0.30188。圧力差は図のみで数表なし。ページは「高次の線積分で今後置き換わる」と注記。論文の許容区間は C_D 3.22〜3.24、C_L 0.99〜1.01、St 0.295〜0.305 など【未確認:記憶】 | 最大 C_D・最大 C_L・ストローハル数 | 同上（明記なし） | 時間積分 30 秒分。ノートPCで数十分、LBM なら数分 |
| 6 | 自然対流 正方キャビティ（de Vahl Davis 1983、熱流体） | de Vahl Davis, Int. J. Numer. Methods Fluids 3, 249-264 (1983), DOI 10.1002/fld.1650030305【確認:書誌】。Pr=0.71、Ra=1e3〜1e6、左右壁が高低温・上下断熱 | 論文の表。平均ヌセルト数【確認:二次=arXiv physics/0305049 の比較表】: Ra=1e4 で 2.243、1e5 で 4.519、1e6 で 8.800。Ra=1e3 の 1.118 は【未確認】。最大速度・その位置も論文にある。後年 Hortmann ら 1990 が 2.245/4.522/8.825 とより厳密な値（二次で確認） | 平均 Nu、壁中央の Nu、最大 u, v とその位置。差 1% 以内が目安【未確認:目安】 | 数表は事実。原論文は Wiley 有料 | 格子 41²〜81² でノートPC 数秒〜分 |
| 7 | Sod 衝撃波管（圧縮・1D） | Sod 1978（J. Comput. Phys. 27）。左 (ρ,u,p)=(1,0,1)、右 (0.125,0,0.1)、γ=1.4、x∈[0,1]、隔膜 x=0.5、t=0.2 【確認:左右の状態は検索で一致／t=0.2・γ・隔膜位置は【未確認】】。Toro の教科書に厳密リーマン解の手順 | 厳密解（式から自分で計算できる。誰でも） | ρ・u・p の分布の L1 誤差、衝撃波・接触・膨張波の位置。格子 400 点で L1 密度誤差 1e-2 程度（目安は推定） | 式は事実。Toro の本は有料だが手順は一般的 | 1D。秒 |
| 8 | 後ろ向きステップ（層流、Armaly 1983） | Armaly, Durst, Pereira, Schönung, J. Fluid Mech. 127, 473-496, DOI 10.1017/S0022112083002839【確認:書誌】。Re の定義が複数（段高・入口平均・最大速度の 2/3）なので要注意【確認】 | 論文の再付着長さの図・表。Feel++ のページに部分的な表あり（Re≈300 まで）【確認:存在】。数値計算側の Re=800 の再付着 x_r/h≈11.55（arXiv 2507.16509・二次）。Gartling 1990 の数値ベンチマークも定番【未確認:原典】 | 再付着長さ、下壁の剥離長。目安は 実測と 3〜5% 以内（Re≲400 は 2D で成立し、それ以上は 3D 効果で実験と数値が離れる【確認】） | 論文は Cambridge 有料。数値は事実 | 2D 数万セル。ノートPCで数分 |
| 9 | 乱流チャネル（DNS、Re_τ=180、Kim–Moin–Moser／Moser–Kim–Mansour） | Kim, Moin, Moser 1987; Moser, Kim, Mansour 1999【未確認:一次の確認】 | 平均速度・乱流強度・レイノルズ応力の DNS データ（公開の表ファイル。入手先 URL は【未確認】）。NASA TMR にも高 Re のチャネルのデータあり（2DFDC）【確認:一覧】 | U+ の対数則（κ≈0.41、B≈5.2 目安）、壁面摩擦速度 | 要確認 | RANS なら秒、LES/DNS は GPU・数時間 |
| 10 | NASA TMR: 2D 零圧力勾配平板・Bump-in-channel（乱流モデルの検証・検証） | https://tmbwg.github.io/turbmodels/ 【確認】。VERIF/2DZP・2DB、検証 2DZP（平板）・2DBFS（後ろ向きステップ）・2DWMH（ハンプ）・2DN00 など多数 | 同サイトに格子・基準解（CFL3D・FUN3D の格子収束値）・実験データ。Web で誰でも取れる（大きいファイルは NASA の large files ページ）【確認:一覧】 | 摩擦係数 Cf、速度分布、再付着点。モデル別の基準値と比較 | 「公開・便宜提供・現状有姿・精度保証なし」。引用要件は書かれていない【確認】 | RANS 2D で ノートPCで数分〜（要・乱流モデル実装） |
| 11 | Taylor–Green 渦 3D（Re=1600、散逸率） | 第1回 High-Order CFD Workshop の Case C3.5（https://cfd.ku.edu/hiocfd.html 【確認:存在】）。参照は van Rees ら 2011 の擬スペクトル DNS（512³）【確認:二次】 | 参照データの置き場は cfd.ku.edu の「reference data」だが現在の直リンクは取れず【未確認】。エネルギー散逸率の時間履歴 | 散逸率の最大値（t≈9 付近）と履歴 | 要確認 | 64³〜256³ で GPU 推奨。ノートPCは 64³ で数分〜 |
| 12 | ダムブレイク（自由表面、Martin–Moyce 1952／Koshizuka–Oka 1996） | Martin & Moyce, Phil. Trans. R. Soc. A 244 (1952)【確認:二次】 | 無次元時間に対する波先位置の実測点。数表の公式配布は未発見【確認:数表は見つからず】。論文の図の読み取りになる | 波先位置 vs 時間、水位残り高さ。誤差は 5〜10% 程度が普通（目安は推定） | 実測値は事実 | 2D VOF/SPH で ノートPCで数分。3D は重い |
| 13 | 周期ハンプ（periodic hill、剥離・再付着、乱流） | ERCOFTAC／NASA TMR の 2Dhill_periodic_compress【確認:一覧】 | TMR の large files に参照【確認】 | 平均速度・剥離・再付着点 | TMR と同様 | LES は GPU |
| 14 | ERCOFTAC クラシックコレクション（実験の標準データベース） | https://www.ercoftac.org 【未確認:今回は読んでいない】 | 会員向けと公開が混在【未確認】 | 乱流・伝熱の実験データ | 登録・再配布の条件が個別【未確認】 | — |

### 最初に入れる 5 問（★）
1. ポアズイユ／クエット厳密解（実装の初歩・収束次数が確認できる）
2. Taylor–Green 渦 2D（減衰・精度次数）
3. 蓋駆動キャビティ（Ghia、Re=100/400/1000）
4. DFG 円柱 2D-1（定常・Re=20、数表が一次ページにある）
5. DFG 円柱 2D-2（非定常・Re=100、渦放出とストローハル数）
次点: 自然対流キャビティ（熱）と Sod（圧縮）。この 2 問で熱・圧縮の分野が 1 本ずつ入る。

注意: 許容誤差の「目安」は多くが文献の慣習で、今回の一次ページから確かめたものではない（【未確認】と書いた）。目録には「基準値の出典」と「許容の根拠」を別の欄に分け、根拠が無い許容は空にするのがよい。

## ② 参照の実装

| 名前 | URL | ライセンス | 言語 | 学べること | 区分 |
|---|---|---|---|---|---|
| CFD Python（12 steps、Barba） | https://github.com/barbagroup/CFDPython 【確認】 | 文書 CC BY 4.0／コード BSD-3-Clause（2018-03 に MIT から変更） | Python（NumPy） | 1D/2D の移流・拡散・Burgers・ポアソン、2D NS のキャビティ・チャネル | 写してよい（表示義務のみ）。**最初の教材向き** |
| PhiFlow（TUM-PBS） | https://github.com/tum-pbs/PhiFlow 【確認】 | MIT | Python（NumPy/PyTorch/JAX） | 微分可能な格子法（スタガード格子の非圧縮流、圧力投影） | 写してよい |
| lettuce（格子ボルツマン） | https://github.com/lettucecfd/lettuce 【確認】 | MIT | Python（PyTorch） | LBM の衝突・衝突則・境界条件、GPU、収束次数の確認コマンド | 写してよい |
| PyFR | https://github.com/PyFR/PyFR 【確認】 | BSD（新）、文書 CC BY 4.0 | Python（Mako の DSL） | 高次の流束再構成法、非構造格子、Taylor–Green・円柱の定番 | 写してよい（重い） |
| SU2 | https://github.com/su2code/SU2 【確認】 | LGPL-2.1 | C++（Python 補助） | 圧縮性・RANS・空力最適化、NASA TMR の検証と相性が良い | LGPL＝動的リンクなら可、改変を配るなら公開。読んで学ぶのは自由 |
| Dedalus | https://github.com/DedalusProject/dedalus 【確認】 | GPL-3.0 | Python（C 拡張） | スペクトル法、Taylor–Green・熱対流の記号的な方程式指定 | **読んで学ぶのみ。写すと GPL の義務** |
| OpenFOAM（Foundation 版） | https://github.com/OpenFOAM/OpenFOAM-dev 【確認】 | GPL-3.0+ | C++ | 有限体積、PISO/SIMPLE、乱流・熱・自由表面（interFoam）、公式チュートリアルに多くの検証問題 | **読んで学ぶのみ（GPL）**。巨大 |
| Basilisk | https://basilisk.fr/ 【確認:Free Software の表記のみ】 | GPL-3.0 とされる（二次情報。COPYING 未確認） | Basilisk C | 適応格子、VOF、ダムブレイク等の tests/ が検証の宝庫 | **読んで学ぶのみ（GPL 扱い）** |
| OpenLB | https://www.openlb.net/ 【確認:検索結果】 | GPL-2.0 | C++ | LBM の多数のテスト問題（円柱など） | 読んで学ぶのみ |
| Palabos | https://gitlab.com/unigespc/palabos 【確認】 | AGPL-3.0 | C++ | LBM、並列、ネットワーク越しでも公開義務 | **読んで学ぶのみ（AGPL は特に注意）** |

上位 3 件（推奨）: ①CFD Python（教材・BSD/CC BY）、②PhiFlow（MIT、格子法の現代的な実装）、③lettuce（MIT、LBM）。圧縮性・乱流の検証には SU2（LGPL）を参考にする。大きさの目安は未計測（clone しないため）。

## ① 理論の資料（ライセンスが明確なもの）

| 資料 | 内容 | ライセンス | AI 利用の禁止条項 |
|---|---|---|---|
| CFD Python（Barba）の notebook 本文 | 12 steps で離散化と NS の基礎 | CC BY 4.0【確認】 | 明文なし（ページに見当たらず） |
| MIT OCW（例: 流体力学・数値法の講義） | 講義ノート | 原則 CC BY-NC-SA 4.0【未確認:個別講義】 | 個別に確認が必要。NC のため商用利用に注意 |
| TU Delft OCW・Open Textbooks | 流体力学・数値流体の教科書 | 多くが CC BY 系【未確認:個別】 | 未確認 |
| NASA TMR の理論ページ（乱流モデル方程式） | SA・SST 等の定義式 | 公開・現状有姿【確認】 | 明文なし |
| PyFR の文書 | 高次法の理論 | CC BY 4.0【確認】 | 未確認 |
| Toro「Riemann Solvers…」、Ferziger–Perić 等の定番の本 | 有料。**取り込まず参照のみ**（購入資料の扱い） | 著作権あり | 不明（取り込まない） |

注意: 今回 MIT OCW・TU Delft の個別ページは読んでいない。採用する前に 1 冊ずつ利用条件を確認すること。

## 注意点まとめ
- 有料誌の原典（Ghia、de Vahl Davis、Armaly）は取得できず、数表の確認は二次情報。取り込む数値は原典と突き合わせてから。
- 一次ページで数表が読めて確認できたのは DFG 円柱 2D-1・2D-2 だけ。他は式（厳密解）か二次の確認。
- 乱流・圧縮・自由表面の許容誤差は文献ごとに違う。許容を決めた根拠の欄が空のベンチマークは「参考」扱いにする。
- turbmodels.larc.nasa.gov は証明書の不一致で取得できず、現行は https://tmbwg.github.io/turbmodels/（GitHub Pages）。
- GPL/AGPL のコードは写さない。Palabos は AGPL なので特に。

## 電磁気・電磁界解析 目録の下書き（2026-12-12 調査）
確認済 = 今回ページを読んで確かめた。未確認 = 既知の知識で書いたが今回は裏取りしていない。

## ③ ベンチマーク（★ = 最初の 5 問）
| # | 問題・分野 | 定義の出典 | 基準値の入手先・形 | 比べる量・許容の目安 | 条件 | 重さ |
|---|---|---|---|---|---|---|
| 1 ★ | TEAM 7 非対称導体（穴あり）渦電流 / 渦電流 | https://www.compumag.org/wp/wp-content/uploads/2018/06/problem7.pdf （確認済。ただし PDF は画像スキャンで文字なし。OCR か手入力が要る） | 実測（Fujiwara & Nakata, COMPEL 9(3) 1990, pp.137-154）。数表は PDF の図・表。COMSOL 文書と NGSolve の TEAM-7 に基準データが載る（https://ngsolve.github.io/TEAM-problems/TEAM-7/team7.html、確認済だが本文の数値は未取得）。NGSolve 側は MIT | 線 y=72mm,z=34mm の Bz、z=19mm の Jy（x 0〜288mm）、50 Hz と 200 Hz。許容は実測のばらつき込みで数 % 〜 10 %（目安・未確認） | Compumag は利用条件の明記なし（問い合わせが要る）。NGSolve リポジトリは MIT | 3D 渦電流。中（数十万自由度） |
| 2 ★ | 導体球・円柱の渦電流の解析解（TEAM 2 は無限長円柱、TEAM 6 は一様磁界中の球） / 渦電流 | TEAM 2 problem2.pdf、TEAM 6 problem6.pdf（同じ uploads/2018/06/ 配下、題名のみ確認） | 解析解（ベッセル関数。教科書の式）。誰でも作れる | 渦電流損失・遮蔽係数。許容 1 % 以下 | 解析解は自由。PDF は Compumag の条件未明記 | 軽（2D・軸対称で足りる） |
| 3 ★ | 無限長直線導線の磁界・同軸線路の静電界／静磁界・インダクタンス / 静電界・静磁界 | 教科書（理論）。出典は自分で式を書く | 解析解（B=μ0I/2πr、同軸の C・L の閉形式） | 磁束密度分布 L2 誤差、C・L。許容 0.1〜1 %（メッシュ収束で示す） | 自由 | 極軽 |
| 4 ★ | 平行平板コンデンサ／誘電体球の電界 / 静電界 | 教科書 | 解析解（球は内部一様 3ε0/(ε+2ε0) E0 倍） | 電界・容量。許容 0.1〜1 % | 自由 | 極軽 |
| 5 ★ | Mie 散乱（誘電体球・平面波）/ FDTD・散乱 | Meep の例（mie_scattering、確認済）。理論は Bohren & Huffman 本 | 解析解を PyMieScatt（Meep の例が使用）等で計算。Meep の差分断面積の例は分解能 20 で誤差 2.2%、25 で 1.5%（確認済） | 散乱効率（断面積÷πr²）。許容 2〜5 % | Meep は GPL-2.0。PyMieScatt のライセンスは未確認 | 3D FDTD 中。2D 円柱版なら軽 |
| 6 | TEAM 13 3D 非線形静磁界 / 静磁界 | problem13.pdf（確認済の題名） | 実測の表。NGSolve に TEAM-13 あり（確認済） | 磁束密度・力。許容 数 % | 同上 | 中（非線形 3D） |
| 7 | TEAM 24 非線形過渡回転試験装置 / 回転機・過渡 | problem24.pdf。NGSolve に TEAM-24 あり | 実測（トルク・電流など） | 許容 数 % | 同上 | 重い（過渡・非線形・回転） |
| 8 | TEAM 21 ファミリー 3D 漏れ磁束損失 / 渦電流・損失 | problem-21-family-v-2009.pdf と更新版 2021/04（確認済） | 基準解・実測（版により異なる。未確認） | 損失・磁束密度 | 同上 | 重い |
| 9 | TEAM 20 3D 静力 / 静磁界・力 | problem20.pdf | 実測・数表（未確認） | 力 | 同上 | 中 |
| 10 | TEAM 23 永久磁石の力 / 静磁界・力 | problem23.pdf。NGSolve に TEAM-23 あり | 実測 | 力 | 同上 | 中 |
| 11 | TEAM 17 ジャンピングリング／TEAM 28 電磁浮上 / 過渡・力 | problem17.pdf, problem28.pdf | 実測・数表（未確認） | 変位・力 | 同上 | 中〜重 |
| 12 | TEAM 18・19・29 空洞共振器・導波管（高周波）/ 高周波 | problem18/19/29.pdf（題名のみ確認） | 数表（未確認）。矩形導波管・空洞の共振周波数は解析解あり（教科書） | 共振周波数。解析解なら 0.1〜1 % | 同上 | 中 |
| 13 | TEAM 30a/30b 誘導電動機（30b は解析解）/ 電動機 | problem30a.pdf, problem30b.pdf（題名確認） | 30b が解析解 | トルク・すべり | 同上 | 中 |
| 14 | 電気学会 IPM モータの標準モデル / 電動機 | 技術報告 TR-1094、TR-1244（iee.jp、確認済の存在のみ）。誘導機版も 2015 年の論文あり | 実測と各解析法の比較。モデルデータの公開有無は未確認 | 鉄損・トルク | 学会資料。利用条件未確認 | 重い（3D 損失） |
| 15 | FEMM の例題（モータ・磁気回路）/ 電動機・静磁界 | FEMM wiki の例題・ユーザー寄稿 | 基準値は無い。FEMM 同士の相互比較のみ | 参考のみ | Aladdin 無償公衆許諾 | 軽 |

JMAG 公開カタログ（https://www.jmag-international.com/products/catalog_download/ ）はモデルデータ付き例題があるが、IEEJ 標準モデルとの対応は確認できず。商用ソフトの出力は基準値にしない方がよい。
FEMM のダウンロードページから、EM 以外にも COMSOL・NGSolve が TEAM 7 の基準を持つ点は、基準の写しを取るときの近道。

## ② 参照の実装
| 名前 | URL | ライセンス | 区分 | 規模・言語 | 学べること |
|---|---|---|---|---|---|
| MFEM | https://github.com/mfem/mfem | BSD-3（確認） | 写してよい | 星 2.3k・C++ | H(curl) 要素、Maxwell の例（examples/miniapps に有るはずだが未確認） |
| scikit-fem | https://github.com/kinnala/scikit-fem | BSD-3（確認） | 写してよい | 星 690・純 Python | 小さく読める FEM。AI チームの作る Python 実装の手本に最適 |
| FEniCSx (DOLFINx) | https://github.com/FEniCS/dolfinx | LGPL-3 以上（確認） | 動的リンクなら可・コピーは注意 | 星 1.3k・C++/Python | 弱形式の書き方、Nédélec 要素 |
| pyleecan | https://github.com/Eomys/pyleecan | Apache-2.0（検索結果で確認） | 写してよい | Python | 電動機の設計・FEMM 連携（Windows 限定） |
| NGSolve TEAM-problems | https://github.com/NGSolve/TEAM-problems | MIT（確認） | 写してよい | 小 | TEAM 7・13・23・24 の解法と基準データ。最重要 |
| Elmer FEM | https://github.com/elmercsc/elmerfem | GPL-2 / LGPL-2.1 の併記（確認） | GPL 区分（読むのみ） | 星 1.8k | 静磁界・渦電流・電動機 |
| GetDP + Gmsh | https://getdp.info/ | GPL-2 以上（確認。閉源への組込みは別ライセンスが要る） | GPL 区分 | 大 | Maxwell の式を定式化どおり書く。電動機・導波路の例 |
| FEMM | https://www.femm.info/ | Aladdin Free Public License（確認）。Triangle・Lua は別条件 | 条件を読んでから | Windows・C++ | 2D 静磁界・電動機の定番。pyFEMM で自動化 |
| openEMS | https://github.com/thliebig/openEMS | GPL-3（確認） | GPL 区分 | 星 819・C++/Python | EC-FDTD、導波管・アンテナ |
| Meep | https://github.com/NanoComp/meep | GPL-2（確認） | GPL 区分 | 星 1.9k | FDTD と Mie の検証例 |

GPL のコードは読んで学ぶのはよいが、アプリへ写すと義務が生じる。

## ① 理論の資料（今回は候補のみ。ライセンスは未確認）
| 資料 | 状況 |
|---|---|
| MIT OCW 6.007・6.630 などの電磁気講義 | CC BY-NC-SA（一般に。個別は未確認）。非営利条件に注意 |
| FEniCSx tutorial（J. Dokken） | 公開。ライセンス未確認 |
| MFEM の examples ドキュメント | 本体は BSD-3 |
| Jin『The Finite Element Method in Electromagnetics』・Taflove『Computational Electrodynamics』 | 市販書。AI 利用の可否は購入物の扱いとして未確認。埋込は避ける |
| GetDP / Gmsh 公式チュートリアル | GPL 系。読むのみ |
生成 AI の利用を禁じる明文は、今回確かめた範囲では見つけていない（網羅はしていない）。

## 注意
- Compumag の TEAM 資料は利用条件の記載が無い（確認済）。基準値をリポジトリへ同梱せず、URL と取得手順だけ持つか、Compumag へ照会する。
- TEAM 7 の PDF は画像のみ。数値はデジタル化が必要で、写しの誤りが検証を狂わせる。NGSolve・COMSOL の基準データと突き合わせる。
- 実測値は誤差を含む。許容は解析解で 1 % 以下、実測で数 % 〜 10 % と分けて持つ。
- 解析解の問題（#2〜#5）はライセンスの心配が無く、最初の関門に向く。

## モータ制御・センサレス・パワエレ 調査下書き（2026-12-12）
確認の凡例: 【確認】=今回ページを読んで確認 / 【検索のみ】=検索結果の抜粋のみ / 【未確認】
注意: WebFetch は小型モデルの要約を返すため、ライセンス文言の原文確認ではない。取り込み前に原文確認が要る。

## ③ ベンチマーク・基準データ（最重要）
| # | 候補 | 内容 | 出典URL | 利用条件 | 確認度 | 最初の5件 |
|---|---|---|---|---|---|---|
| B1 | PMSM の解析式（dq 電圧方程式・トルク式） | did/dt=(ud+p·ω·Lq·iq−Rs·id)/Ld、diq/dt=(uq−p·ω(Ld·id+Ψp)−Rs·iq)/Lq、T=3/2·p·(Ψp+(Ld−Lq)id)·iq。定常 dq・MTPA・電圧円/電流円で検算 | https://upb-lea.github.io/gym-electric-motor/parts/physical_systems/electric_motors/pmsm.html | 式は一般知識。ページ自体は MIT repo の docs | 【確認】 | ★ |
| B2 | GEM 既定の PMSM 定数 | Rs=18mΩ, Ld=0.37mH, Lq=1.2mH, p=3, J=0.03883 kg·m²（Ψp は既定値ページに無し）。出典の記載なし＝実機の根拠は不明 | 同上 | MIT（repo） | 【確認】出典無し | ★（模擬の仮定の例として） |
| B3 | MATLAB Motor Control Blockset の mcb.getPMSMParameters('Teknic2310P' / 'BLY171D') | 構造体 p,Rs,Ld,Lq,J,FluxPM。BLY171D の例は p=4, Rs=0.75Ω, Ld=Lq=1mH。Teknic2310P は表面磁石形（Ld≈Lq）なのに例で Lq=2·Ld と置く記述があり注意（利用者フォーラム情報） | https://www.mathworks.com/help/mcb/ref/mcb.getpmsmparameters.html | MathWorks 文書。AI 利用・再配布の条件は未確認。数値はこちらで MATLAB 実行が必要＝取り込みは値の引用に留める | 【検索のみ】 | ★ |
| B4 | Microchip AN1078（センサレス FOC＋SMO）／AN1292（PLL 推定器）／AN1299（単一シャント＋弱め界磁） | 方式の代表アプリノートと付属のソース。付属モータ定数・チューニング手順（Tuning Guide DS70000638A）あり | https://www.microchip.com/en-us/application-notes/an1292 （403・直接読めず）、PDF: https://www.microchip.com/content/dam/mchp/documents/OTH/ApplicationNotes/ApplicationNotes/01292A.pdf | 利用条件・AI 利用可否: 未確認（ページ 403）。ソースは Microchip ライセンス（未確認） | 【検索のみ】 | ★ |
| B5 | Paderborn 大 PMSM 温度データ（Kirchgässner ら） | 試験台の実測。2Hz、138→185時間、profile_id 別。温度・電流・電圧・速度・トルク。センサレス推定誤差の基準ではなく、dq の電圧・電流・トルクの実測整合に使う | https://www.kaggle.com/wkirgsn/electric-motor-temperature ／ 論文 arXiv 2003.07273 | ライセンス未確認（Kaggle ページ中身を取れず）。引用要求あり | 【検索のみ】 | ★（実測の唯一の公開例） |
| B6 | センサレス手法の比較論文（Luenberger/SMO/MRAS/EKF 同一モデルで比較、2026） | 公開データ無し・シミュレーション比較。低速で逆起電力法の精度が落ちるという共通の知見 | https://csdlkhoahoc.hueuni.edu.vn/data/2026/8/Atigb_2026.pdf | 未確認 | 【検索のみ】 | |
| B7 | TI InstaSPIN-FOC（FAST）ユーザーガイド SPRUHJ1 と TI の標準試験モータ Anaheim BLY172S | 定数同定の例。BLY172S の Rs/Ls のデータシート値と同定が一致（element14 ブログ、利用者投稿）。TI の公式な標準定数表は見つからず | https://www.ti.com/document-viewer/lit/html/SPRUHJ1 | TI 文書の AI 利用条件: 未確認。FAST は ROM 固定の非公開観測器（実装は学べない） | 【検索のみ】 | |
| B8 | Modelica Standard Library の Machines の例（誘導機・同期機の標準例） | 検証済みの参照モデル、例の定数付き。OpenModelica で動かせば基準波形が得られる | https://github.com/modelica/ModelicaStandardLibrary | BSD-3-Clause（パッケージ全体）【確認】 | 【確認】 | ★（ライセンス明確で定数付きの標準例） |
| B9 | Simscape Electrical の PMSM FOC 例（3kW・3000rpm・Ld=Lq） | ステップ応答の期待形を知る材料 | https://www.mathworks.com/help/sps/ug/power-motordrive-PMSM-FOC.html | 数値は未取得。MathWorks 文書 | 【検索のみ】 | |
| B10 | ST MC SDK（X-CUBE-MCSDK）・Infineon・Renesas のアプリノート | 付属モータ定数（ST は Hurst・Shinano 等）。今回 404/不明 | 未確認 | 未確認 | 【未確認】 | |
| B11 | 代表論文（URL未取得＝書名のみ）: Chen ら 2003 拡張EMF（EEMF）、Utkin SMO、Morimoto ら EEMF 観測器、Krause "Analysis of Electric Machinery"（誘導機・dq の標準式）、Holtz 2006 "Sensorless control of induction machines" | 方式ごとの原典。数値の基準ではなく式の根拠 | 【未確認】 | 論文は著作権。式の引用のみ | 【未確認】 | |
| B12 | SVPWM の解析値（検算） | 線形変調の相電圧の最大＝Vdc/√3（線間 Vdc/√2 相当の正弦では最大 0.577·Vdc、3次高調波注入で正弦PWMの 1.155倍）。一般の定理で外部URL未取得 | 【未確認】（一般知識。教科書で確認） | | 【未確認】 | ★（コードで検算できる） |

最初の5件案: B1（解析式）、B8（Modelica 標準例）、B3（MathWorks の定数）、B5（実測）、B12（SVPWM 上限）。B4 は読めた段階で追加（方式の代表アプリノート）。
欠け: センサレスの推定誤差・始動・弱め界磁の「公開された基準数値」は見つからず。公開データ無しと判断し、同一モデルで「真値−推定値」を模擬内で測る方針を勧める。

## ② 参照の実装
| repo | URL | ライセンス | 大きさ・言語 | 学べること | 区分 |
|---|---|---|---|---|---|
| gym-electric-motor | https://github.com/upb-lea/gym-electric-motor | MIT【確認】 | Python（PyPI） | PMSM/SynRM/EESM/SCIM/DFIM と DC のモデル・インバータ・ODE。dq の式の参照実装 | 写してよい（MIT・著作表示） |
| Modelica Standard Library | https://github.com/modelica/ModelicaStandardLibrary | BSD-3-Clause【確認】v4.1.0 | Modelica | 電動機（誘導機・同期機）の標準モデル・例 | 写してよい |
| SimpleFOC (Arduino-FOC) | https://github.com/simplefoc/Arduino-FOC | MIT【確認】 | C++、約1.5千コミット、3.2k★ | FOC・SVPWM・PID の簡潔な実装。公式にはセンサレス観測器なし（フォークにあり、未確認） | 写してよい |
| ODrive | https://github.com/odriverobotics/ODrive | MIT【確認】（v3.x firmware は NRND） | C++/Python | FOC・電流制御・エンコーダ。観測器の有無は未確認 | 写してよい |
| VESC bldc firmware | https://github.com/vedderb/bldc | GPL v3【確認】 | C。mcpwm_foc.c は 5,435 行・172KB。HFI あり | 観測器・HFI・弱め界磁・始動の実装が最も豊富 | 読んで学ぶのみ。写すと GPL の義務（アプリ全体に及ぶ） |
| STM32 MC SDK | https://github.com/STMicroelectronics/x-cube-mcsdk は 404 | 未確認（ST の SLA0044 等の可能性） | C | 未確認。取得先 st.com で確認 | 保留 |
| Microchip AN1078/AN1292 付属ソース | 上記 | 未確認 | C | SMO・PLL 推定器 | 保留 |
| PLECS/PSIM 公開例 | PSIM チュートリアル: https://2023.help.altair.com/psim-tut/tutorials/Tutorial%20-%20Motor%20Control%20Design%20Suite.pdf | 未確認 | 商用ツール | 例の設計手順 | 参考のみ |
上位3件: gym-electric-motor、Modelica Standard Library、SimpleFOC。VESC は学習用に別格だが GPL。

## ① 理論の資料
| 資料 | URL | ライセンス | AI 利用の明文 |
|---|---|---|---|
| MIT OCW 6.685 Electric Machines（Kirtley, 2013） | https://ocw.mit.edu/courses/6-685-electric-machines-fall-2013/ | CC BY-NC-SA 4.0【確認】 | 明文なし（今回のページには無し） |
| TU Delft OCW Electronic Power Conversion | https://ocw.tudelft.nl/courses/electronic-power-conversion/ | CC BY-NC-SA 4.0【確認】 | 明文なし。2027年2月にプラットフォーム入替予告（URL変更・一部消滅） |
| Krause "Analysis of Electric Machinery and Drive Systems" | URL未取得 | 書籍・著作権 | 【未確認】 |
注意: NC（非営利）条項は商用の製品への取り込みを制限しうる。AI の利用可否は各サイトの利用規約を別途確認。MIT OCW・TU Delft の個別規約は未読。

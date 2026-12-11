# GSVR Companion

Play your own copy of **Half-Life** (+ Opposing Force, Blue Shift, Ricochet, DMC), **Counter-Strike 1.6**, **Sven Co-op**, **Warcraft III**, **ROSE Online** and **Ragnarok Online** in VRChat. Bring your own game: the companion converts maps, models and sounds from the games installed on **your** PC.

**[Download & instructions](https://devilblader87.github.io/gsvr-companion/)** | **[Latest release](https://github.com/Devilblader87/gsvr-companion/releases/latest)** | **[Discord](https://discord.gg/nc2rw6Snx)** | [Changelog](CHANGELOG.md)

## Quick start

1. Download `GSVR-Setup.exe` from the [latest release](https://github.com/Devilblader87/gsvr-companion/releases/latest) and install it.
2. Start the companion. Your games are found automatically; press **Start** (1-click setup) to build what is needed.
3. In VRChat: **Settings -> Comfort & Safety -> Allow Untrusted URLs: on**.
4. Press "Open world in VRChat" (or use a link below) and join.

PC (Windows) VRChat only. Linux / Steam Deck: see [Proton](#linux--steam-deck-proton). The companion UI is available in English, Japanese and German.

## Worlds

| World | Game you need | Status | Link |
|---|---|---|---|
| GSVR - Half-Life (campaign, mod hub with Opposing Force, Blue Shift, Ricochet, DMC, Sven Co-op) | Half-Life (+ mods / Sven Co-op) | alpha | [open](https://vrchat.com/home/world/wrld_b0402df7-7bfb-44b2-9406-7aafd8e67e1a) |
| GSVR - Counter-Strike | Counter-Strike 1.6 | alpha | [open](https://vrchat.com/home/world/wrld_5ab8566b-7e6a-4cfb-a0ac-b6d099b94ffb) |
| Warcraft III | Warcraft III 1.21 - 1.31 | alpha | [open](https://vrchat.com/home/world/wrld_71563253-4115-40d3-b165-7cdba23bff06) |
| GSVR - ROSE Online ローズオンライン | ROSE Online | alpha | [open](https://vrchat.com/home/world/wrld_3a03fa73-b6c8-4116-8785-40fbe353b9b2) |
| GSVR - RO (Ragnarok Online) | Ragnarok Online (your own client install) | alpha | [open](https://vrchat.com/home/world/wrld_9b3f4e50-27c3-4d0e-b6d6-394957a6748c) |

Each world only needs the game it is built from. A banner at each world's spawn shows its current status and changes.

## How it works

The companion reads your game install, converts maps, models and sounds on your PC and serves them to VRChat on `127.0.0.1` only. The VRChat worlds contain no game files, and nothing is downloaded. Nothing is shared, except optionally Warcraft III fan maps (and Counter-Strike custom maps) between friends via the GSVR relay; Blizzard's own maps and game data are never sent, and this can be switched off.

## Per-game notes

**Half-Life family.** Half-Life, Opposing Force, Blue Shift, Ricochet and DMC are found through Steam. Installs without Steam or in other folders can be picked in the **Games** tab (Advanced view). Each mod uses your own install; models Steam does not ship get stand-ins.

**Counter-Strike.** Counter-Strike 1.6 is found through Steam; custom maps are shared through the relay.

**Sven Co-op.** Found through Steam; its co-op maps (Sven weapons, monsters and allies) are played in the Half-Life hub world.

**Warcraft III.** Classic installs 1.21 - 1.31 (your own copy). Melee, tower defense and other custom maps on a table, with friends. **Map sharing:** when the host plays a fan map a friend does not have, only that map file is passed on through the relay and saved in the friend's `Warcraft III\Maps\Download\GSVR` (it also works in the real game). Switch it off in the settings ("Load maps from host automatically"). Texts and dialogs come from your own install.

**ROSE Online (alpha).** The install is found automatically (registry, Steam, usual folders); otherwise set the "ROSE Online folder" in the Games tab or start with `--rose-install <folder>`. On first join the zone, avatar and lobby packs are built from your own install, about 1 minute per zone, in the background (progress is shown in the world's load room); they are cached. Zone loads in the world can still take 1.5 to 2.5 minutes, neighbour zones are preloaded.
Zones (0.9.49): Birth Island, Valley of Luxem Tower, Adventurer's Plain, Breezy Hills, Canyon City of Zant, El Verloon Desert, Anima Lake, Forest of Wisdom, Kenji Beach, Gorge of Silence, Goblin Cave (B1-B3), Junon Polis, Dolphin Island, Junon Clan Field, clan hideout; Luna: Magic City of Eucar, Mana Snowfields, Arumic Valley, Crystal Snowfields, Freezing Plateau, Luna Clan Field; Eldeon: Refuge Xita, Shady Jungle.
Co-op up to 4, parties (with party voice), clans and a global chat. Original skill effects, skill tooltips, 3 x 30 bag, second job change, level cap 250, bows/guns use ammo, all NPCs and most quests run.

**Ragnarok Online (alpha, since 0.9.62; much extended in 0.9.63, 0.9.64 and 0.9.65).** Bring your own game: you need your own Ragnarok Online client on this PC (start it once so it finishes updating). Short how-to:
1. Install and start the companion. It looks for Ragnarok Online by itself (registry, Steam, usual folders); if it is not found, choose the game folder (the one with `data.grf`) in the Ragnarok Online row.
2. In VRChat: **Settings -> Comfort & Safety -> Allow Untrusted URLs: on**.
3. Open the world [GSVR - RO](https://vrchat.com/home/world/wrld_9b3f4e50-27c3-4d0e-b6d6-394957a6748c) (or press "Open world" in the companion).
On the first visit the maps, characters, monsters, interface and sounds are built from your own install on your PC (a few minutes, cached; outdated packs rebuild by themselves, or press **Rebuild** in the world row). Since 0.9.63: the original Ragnarok windows, ROSE-style laser/click controls, monsters on all maps including the culvert, dungeons and MVPs, the first jobs, skills on monsters, and sound and music from your install. Since 0.9.65: new dungeons (Byalan Island, Sunken Ship, Geffen Dungeon), monsters that cast their original skills, MVPs that summon minions, 24 more first-job skills (Fire Ball, Frost Diver, Teleport, Warp Portal, Safety Wall and more), platinum skill quests, item boxes and potions, fixed desktop walking and window dragging, the Prontera lobby on the open square, and the original window layout with a reset. Since 0.9.64: the Prontera lobby with the original character select, a smooth VR laser with hover highlight, the original skill and status windows, a controls window with rebinding, second jobs, cards and pets, more maps, Kafra storage, NPC shops, status effects, heal and buffs on party members, elemental arrows, 16 players fighting together, all MVPs, and a Fly/Butterfly Wing fix. Help on [Discord](https://discord.gg/nc2rw6Snx).

## 日本語クイックスタート

自分のPCにインストールした Half-Life、Counter-Strike 1.6、Sven Co-op、Warcraft III、ROSE Online、Ragnarok Online(ラグナロクオンライン)を VRChat で遊べるツールです(ゲームは各自でご用意ください)。
1. [ダウンロードページ](https://devilblader87.github.io/gsvr-companion/)から `GSVR-Setup.exe` をダウンロードしてインストールします。
2. コンパニオンを起動すると、ゲームが自動で検出されます。「スタート」を押すと準備が始まります。
3. VRChat の設定 → Comfort & Safety → 「Allow Untrusted URLs(信頼されていないURL)」をオンにします。
4. 「VRChatでワールドを開く」を押して参加します。
Ragnarok Online はご自身のクライアントのインストールが必要です(見つからない場合は、コンパニオンの Ragnarok Online の行で `data.grf` があるフォルダを選びます)。ワールド: [GSVR - RO](https://vrchat.com/home/world/wrld_9b3f4e50-27c3-4d0e-b6d6-394957a6748c)
0.9.63 で、オリジナルのウィンドウ、ROSE風のレーザー/クリック操作、全マップのモンスター(下水道・ダンジョン・MVP含む)、1次職、モンスターへのスキル、お手持ちのクライアントからの効果音とBGMに対応しました。0.9.65 では、新ダンジョン(ビャラン島、沈没船、ゲフェンダンジョン)、モンスターが原作のスキルを使い、MVPが手下を召喚、1次職のスキルが24種追加(ファイアーボール、フロストダイバー、テレポート、ワープポータル、セーフティウォールなど)、プラチナスキルクエスト、アイテムボックスとポーション、デスクトップでの移動とウィンドウドラッグの修正、広場に立つプロンテラのロビー、原作のウィンドウ配置とリセットが加わりました。0.9.64 では、プロンテラのロビー(原作のキャラクター選択)、なめらかなVRレーザーとホバー表示、原作のスキル・ステータスウィンドウ、キー割り当てができる操作ウィンドウ、2次職、カードとペット、マップの追加、カプラ倉庫、NPCショップ、状態異常、パーティメンバーへの回復とバフ、属性矢、16人での共闘、全MVP、ハエの羽・蝶の羽の修正が加わりました。
Windows PC の VRChat のみ対応です。質問・不具合報告は [Discord](https://discord.gg/nc2rw6Snx) へ。

## Linux / Steam Deck (Proton)

The Windows build also runs under Wine/Proton. Since 0.9.42.1 it looks for VRChat's log in VRChat's own Proton prefix (`steamapps/compatdata/438100/pfx/.../LocalLow/VRChat/VRChat`) in your Steam libraries, so it sees which world you joined. If the status still says "not in a world yet" while you are in a GSVR world, start `gsvr-cli.exe --companion` with `--vrchat-log-dir <the folder that holds output_log_*.txt>`.

## Troubleshooting

- **The world says the companion is missing:** start the companion and make sure *Allow Untrusted URLs* is on in VRChat.
- **A game is not found:** set its folder in the **Games** tab (Advanced view); it shows where each game was found (Steam, registry, folder scan or by hand).
- **The first load is slow:** the first build converts your game data and is cached; later loads are much faster. ROSE builds in the background, about 1 minute per zone.
- **The menu is hard to click in VR:** set VRChat's *Forced Camera Near Distance* to *None*.
- **A Warcraft III map behaves like before an update:** update the companion; a new version rebuilds the maps by itself the next time they are played.
- **No update banner on 0.9.49 / 0.9.49.1:** switch to the **Advanced view** once (button at the top); the yellow "Update available" bar appears there. Later versions show updates in both views and update automatically.

## Need for Speed Underground 2 (test)

A beta-channel test build for the Need for Speed Underground 2 world (bring your own game: you need your own NFSU2 install). Cars are built from your own install: wheels, dark reflective glass, shadow, licence plate and exhaust look like in the game, other players' cars show up as ghost cars in multiplayer races, the career data is read from your install, and every race event of the game is a track. Several packs now travel in one download, so rooms, tracks and cars load faster. Beta 8 adds sharper track textures, fixed car lights and paint colours, background track preparation and the original menu art and font from your install. Beta 16 makes it load much faster: fewer requests back to back, and music can stream while you drive. Get it through the beta channel (see below); the normal releases are not affected.

## Unreal Tournament 2004 (beta)

A beta-channel build for the Unreal Tournament 2004 deathmatch world. Bring your own game: you need your own UT2004 install; the game list has a "Get Unreal Tournament 2004" button that opens the OldUnreal download page in your browser. Your maps, models and sounds are converted on your PC, and no game files are shipped. Models and weapons are animated, and muzzle flashes and impacts use the game's own effect settings. The world is not public yet. Beta only; the normal releases are not affected.

## Beta channel (test builds)

Test builds for new games (right now Need for Speed Underground 2 and Unreal Tournament 2004) are published as pre-releases tagged `beta/<version>` (from 0.9.67-beta.1 on). To get them, install `GSVR-Setup-beta.exe` from the newest beta release once (it starts on the Beta channel), or switch an installed 0.9.67+ companion to **Settings -> Update channel -> Beta** (Advanced view); the companion then updates itself to the newest test build. **Stable** stays the default and only gets regular releases. Beta builds can be unfinished; switch back to Stable at any time (you keep the installed version until the next stable release is newer).

**Deutsch:** Testversionen für neue Spiele (derzeit Need for Speed Underground 2 und Unreal Tournament 2004) erscheinen ab 0.9.67-beta.1 als Vorabversionen mit dem Tag `beta/<Version>`. Du bekommst sie, indem du einmal `GSVR-Setup-beta.exe` aus der neuesten Beta-Version installierst (startet im Beta-Kanal) oder in einem Companion ab 0.9.67 **Einstellungen -> Update-Kanal -> Beta** wählst (erweiterte Ansicht); der Companion aktualisiert sich dann selbst auf die neueste Testversion. **Stabil** bleibt der Standard und bekommt nur reguläre Versionen. Beta-Versionen können unfertig sein; du kannst jederzeit zurück auf Stabil wechseln (die installierte Version bleibt, bis eine neuere stabile Version erscheint).

Latest beta: **0.9.67-beta.25** (testers first, the public pre-release follows) - faster loading with ready-made start bundles, own Half-Life / Counter-Strike / UT2004 maps and mods listed with a per-map report, the original Need for Speed Underground 2 menus, steering wheel support over VRChat OSC (off by default, Settings), GTA Vice City side job rules and fixes, a faster and more robust converter, and fixes (UT2004 map crash, a failing pack is no longer retried every 30 minutes). Everything new is opt-in for worlds.

## Save backup / import (experimental)

Worlds can export a save slot: the world writes the data into the VRChat log, the companion collects it and writes a plain `.gsvrsave` file (JSON) to `Documents/GSVR/Saves/<game>/` (`--save-dir` changes the folder). To bring a file back, start the companion with `--import-save FILE` (or use "Import a save file" on the Games tab); the world then pulls it from `http://127.0.0.1:<port>/save/inbox.txt` when you press IMPORT. Nothing is uploaded; the files stay on your PC. Every save that came from outside the world (an imported file, a re-imported export, a hand-edited file) carries a provenance mark that can only get stricter and is shown as an "IMPORTED" badge in the world. The companion cannot prove a file was not edited. A Half-Life / Opposing Force / Blue Shift `.sav` can be imported too (level grain: map, skill, health, armor, suit, weapons with clips, ammo; `companion/hl_sav.py`, converted on your PC, the file is hashed into the IMPORTED mark). Code: `companion/saveio.py`, tests: `python3 -I companion/test_saveio.py`.

## Releases & changelog

New versions are published on the [Releases](https://github.com/Devilblader87/gsvr-companion/releases) page; the companion updates itself from there. The full history is in [CHANGELOG.md](CHANGELOG.md).

## License, code signing and privacy

GSVR Companion is free software under the [GNU GPL v3](LICENSE). The Windows binaries are built by GitHub Actions from this source and are **not code-signed**, so Windows SmartScreen may warn on first start (More info -> Run anyway). Verify a download with the SHA-256 file attached to each release or build it yourself; see [code signing and download verification, and the privacy statement](CODE_SIGNING_POLICY.md). The source is in `companion/` and `tools/`; build instructions: `companion/packaging/` (`build_windows.bat`, `.github/workflows/build.yml`).

    GSVR Companion - copyright (C) 2026 the GSVR Companion contributors.
    This program is free software: you can redistribute it and/or modify it under the terms of the GNU General Public
    License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later
    version. It is distributed WITHOUT ANY WARRANTY; see the license for details.

## Notice

Fan project, not affiliated with Valve, Blizzard Entertainment, Epic Games, VRChat, the owners of ROSE Online or Gravity. Counter-Strike and Half-Life are trademarks of Valve Corporation; Warcraft is a trademark of Blizzard Entertainment; Unreal Tournament is a trademark of Epic Games, Inc.; ROSE Online is a trademark of its owners; Ragnarok Online is a trademark of Gravity Co., Ltd.

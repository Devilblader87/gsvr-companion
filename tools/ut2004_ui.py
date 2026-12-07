"""Owner-install UI assets -> additive UTGP.ui; no bundled game assets or scripts.

Texture indices address TEXI, sound indices address AUDI. Glyph rectangles remain
in original atlas pixels, irrespective of the map's texture cap. Missing assets
are explicit so legacy map requests still build, while the pack checker fails.
"""
import copy
import configparser
import os
import struct

import ut2004_pkg as pk
import ut2004_assets as assets
import ut2004_sound as sound
from ut2004_ui_layout import WIDGETS, AMMO_ICONS, WEAPON_ICONS

REQUIRED = ('health', 'shield', 'adrenaline', 'ammo', 'weapon_bar', 'crosshair',
            'hit_messages', 'kill_messages', 'pickup_messages', 'spawn_protection',
            'scoreboard', 'winner', 'map_vote', 'announcer')
FONTS = tuple('UT2003Fonts.' + n for n in (
    'FontEurostile37', 'FontEurostile29', 'FontEurostile24', 'FontEurostile21',
    'FontEurostile17', 'FontEurostile14', 'FontEurostile12', 'FontEurostile9',
    'FontSmallText', 'FontMedium', 'jFontMono800x600')) + tuple(
    '2K4Fonts.' + n for n in ('FontSmallText', 'Impact32') + tuple('Verdana%d' % n for n in range(8, 35, 2)))
MULTI = ('Double_Kill', 'MultiKill', 'MegaKill', 'UltraKill', 'MonsterKill_F', 'LudicrousKill_F', 'HolyShit_F')
SPREE = ('Killing_Spree', 'Rampage', 'Dominating', 'Unstoppable', 'GodLike', 'WhickedSick')
ANNOUNCER = 'AnnouncerMale2k4'
EVENT_SOUNDS = MULTI + SPREE + ('First_Blood', 'HeadShot', 'You_Have_Won_the_Match',
    'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten',
    '5_minute_warning', '3_minutes_remain', '2_minutes_remain', '1_minute_remains',
    '30_seconds_remain', '20_seconds')
TEXT_CLASSES = {
    'XGame': ('MultiKillMessage', 'xKillerMessagePlus', 'xDeathMessage', 'SpecialKillMessage'),
    'UnrealGame': ('KillingSpreeMessage', 'FirstBloodMessage'),
    'XInterface': ('HudBase', 'ScoreBoardDeathMatch'),
    'xVoting': ('MapVotingPage', 'MapVoteMultiColumnList', 'MapVoteCountMultiColumnList'),
}


def layout():
    return dict(widgets=copy.deepcopy(WIDGETS), ammo_icons=copy.deepcopy(AMMO_ICONS),
                weapon_icons=copy.deepcopy(WEAPON_ICONS), reference=[640, 480],
                resolution_scale='min(width/640,height/480)',
                team_rgba=[[200, 0, 0, 255], [50, 64, 200, 255]],
                default_team=1, highlight_rgba=[255, 160, 0, 255],
                elements={
                    'health': ['HudBorderHealth', 'HudBorderHealthIcon', 'DigitsHealth', 'HudHealthALERT'],
                    'shield': ['HudBorderShield', 'HudBorderShieldIcon', 'DigitsShield'],
                    'adrenaline': ['AdrenalineIcon', 'AdrenalineBackground', 'AdrenalineBackgroundDisc', 'AdrenalineAlert', 'AdrenalineCount'],
                    'ammo': ['HudBorderAmmo', 'AmmoIcon', 'DigitsAmmo', 'HudAmmoALERT'],
                    'weapon_bar': ['BarWeaponIcon(%d)' % i for i in range(9)],
                    'crosshair': ['Crosshairs(%d)' % i for i in range(14)],
                    'hit_messages': dict(texture='HudContent.Generic.HUD', alpha_damage=[5, 20, 30], alpha_decay_per_second=120, rgb=[255, 0, 0], emphasis_dot=.7,
                                         uvwh=[[395, 219, 21, -10], [395, 209, 21, 10], [404, 182, 12, 21], [416, 182, -12, 21]]),
                    'kill_messages': dict(console_pos=[.005, .87], console_slots=4, local_slots=8, lifetime=3),
                    'pickup_messages': dict(pos=[.5, .9], lifetime=3, unique=True, linear_fade=True),
                    'spawn_protection': dict(seconds=2, hud_widget=None, cancel_on_fire=True),
                    'scoreboard': dict(max_players=32, box_width=.9375, columns=dict(name=.0625, score=.5, deaths=.6875, net=.8125),
                                       texture='InterfaceContent.Menu.ScoreBoxA', row_heights=[1.5, 1.25, 1.125], gaps=[.25, .125], header_font_heights=3),
                    'winner': dict(scoreboard=True, title_min_width=512, footer_bottom_font_heights=1.5),
                    'map_vote': dict(handler='xVoting.xVotingHandler', page='xVoting.MapVotingPage', majority=.5,
                                     majority_strict=True, majority_min_players=3, all_voted_finishes=True,
                                     timer_setting='VoteTimeLimit', delay_setting='ScoreBoardDelay',
                                     default_vote_seconds=70, default_scoreboard_delay=5, default_midgame_percent=50,
                                     midgame_setting='MidGameVotePercent',
                                     controls=dict(map_list=[.02,.371020,.96,.293104], votes=[.02,.052930,.96,.223770], game_filter=[.199219,.334309,.757809,.0375]),
                                     map_columns=[.6,.2,.2], vote_columns=[.4,.4,.2], fallback='existing_rotation', tie='random_top_excluding_current_if_possible'),
                    'announcer': dict(package=ANNOUNCER, multi_window_seconds=4, multi_window_strict=True, first_blood='First_Blood', headshot='HeadShot',
                                      win='You_Have_Won_the_Match',
                                      multi=[dict(kills=i+2, sound=n) for i, n in enumerate(MULTI)],
                                      spree=[dict(kills=(i+1)*5, sound=n) for i, n in enumerate(SPREE)])},
                animations=dict(pickup_seconds=.6, pickup_scale_rate=.6, weapon_pickup_scale_rate=1.3,
                                damage_digit_seconds=.8, low_health_fraction=.26, low_ammo_fraction=.15,
                                crosshair_pickup_seconds=.4, crosshair_scale_rate=5),
                vr=dict(ammo='weapon', health='small_top_left', shield='small_top_left',
                        weapon_bar='on_change', kill_messages='on_change', pickup_messages='on_change'))


def read_font(p, i):
    """Stock UE2 UFont: glyph array (4 int32 + page byte), texture refs,
    kerning int32, remap flag int32, compact map count. Reject unsupported
    remapped fonts rather than silently assigning wrong Unicode characters.
    """
    e = p.exports[i-1]
    r = pk.R(bytes(p.b[e['off']:e['off'] + e['size']]))
    p.props(r, len(r.b))
    count = r.cidx()
    if not 0 < count <= 65536 or r.o + count * 17 > len(r.b):
        raise ValueError('invalid font glyph count')
    glyphs = []
    for code in range(count):
        x, y, w, h, page = struct.unpack_from('<iiiiB', r.b, r.o)
        r.o += 17
        if min(x, y, w, h) < 0:
            raise ValueError('negative glyph rectangle')
        glyphs.append(dict(codepoint=code, rect=[x, y, w, h], page=page))
    count = r.cidx()
    if not 0 < count <= 256:
        raise ValueError('invalid font page count')
    pages = [r.cidx() for _ in range(count)]
    kerning = r.i32()
    remapped = r.i32()
    mappings = r.cidx()
    if remapped or mappings or r.o != len(r.b):
        raise ValueError('unsupported font remapping/trailing data')
    for g in glyphs:
        if g['page'] >= count:
            raise ValueError('invalid glyph page')
        g['advance'] = g['rect'][2] + kerning
    return dict(glyphs=glyphs, pages=pages, kerning=kerning, line_height=max(g['rect'][3] for g in glyphs))


class Exporter:
    def __init__(self, inst, builder):
        self.inst, self.pb = inst, builder
        self.ui = dict(version=1, hud_layout=layout(), textures={}, materials={}, fonts={}, sounds={}, strings={}, missing=[])

    def missing(self, name):
        if name not in self.ui['missing']:
            self.ui['missing'].append(name)

    def texture(self, p, i):
        name = p.name + '.' + p.full(i)
        if name in self.ui['textures']:
            return self.ui['textures'][name]['index']
        t = assets.convert_texture(pk.read_texture(self.inst, p, i), 16384, rgba_cap=16384)
        if t is None or t['mips'] < 1 or not t['data']:
            self.missing(name)
            return None
        t['name'] = self.pb.name(name)
        index = self.pb.add_texture(('ut2004-ui', p.path, i), lambda: t)
        self.ui['textures'][name] = dict(index=index, width=t['w'], height=t['h'])
        return index

    def material(self, p, i):
        name = p.name + '.' + p.full(i)
        if name in self.ui['materials']:
            return
        cls = p.clsname(p.exports[i-1])
        if cls == 'Texture':
            self.texture(p, i)
            return
        record = dict(cls=cls, properties={})
        self.ui['materials'][name] = record
        for k, v in p.obj_props(i, False).items():
            if isinstance(v, tuple) and v[0] == 'obj':
                ref = self.inst.resolve(p, v[1])
                if ref:
                    record['properties'][k] = ref[0].name + '.' + ref[0].full(ref[1])
                    self.material(*ref)
                elif v[1]:
                    self.missing(name + '.' + k)
            elif isinstance(v, bytes):
                # Preserve native material structs (colour BGRA, vectors, etc.).
                record['properties'][k] = dict(bytes_le=v.hex())
            else:
                record['properties'][k] = v

    def font(self, name):
        ref = sound.lookup_cls(self.inst, name, "Font")
        if not ref:
            self.missing(name)
            return
        p, i = ref
        f = read_font(p, i)
        indices = []
        for page in f['pages']:
            ref = self.inst.resolve(p, page)
            indices.append(self.texture(*ref) if ref else None)
        if None in indices:
            self.missing(name)
            return
        f['pages'] = indices
        self.ui['fonts'][name] = f

    def run(self):
        for name in ('HudContent', 'InterfaceContent', 'Crosshairs'):
            p = self.inst.package(name)
            if p is None:
                self.missing(name)
                continue
            for i, e in enumerate(p.exports, 1):
                if name == 'InterfaceContent' and e['name'] not in ('ScoreBoxA', 'BorderBoxA1', 'SquareBoxA'):
                    continue
                if p.clsname(e) not in ('Package', 'Palette'):
                    self.material(p, i)
        footer = sound.lookup(self.inst, '2K4Menus.NewControls.NewFooter')
        if footer:
            self.material(*footer)
        else:
            self.missing('2K4Menus.NewControls.NewFooter')
        for name in FONTS:
            try:
                self.font(name)
            except (ValueError, IndexError, struct.error) as ex:
                self.missing(name + ': ' + str(ex))
        p = self.inst.package(ANNOUNCER)
        if p is None:
            self.missing(ANNOUNCER)
        else:
            for i, e in enumerate(p.exports, 1):
                if p.clsname(e) != 'Sound':
                    continue
                name = ANNOUNCER + '.' + p.full(i)
                decoded = sound.resolve_sound(self.inst, name)
                if decoded is None:
                    self.missing(name)
                    continue
                rate, pcm = decoded
                self.ui['sounds'][name] = len(self.pb.audio)
                self.pb.audio.append(dict(rate=rate, pcm=pcm.tobytes(), name=self.pb.name(name)))
        # Owner-local localized strings, never embedded in converter source.
        for package, classes in TEXT_CLASSES.items():
            folder = os.path.join(self.inst.root, 'System')
            files = {f.lower(): f for f in os.listdir(folder)} if os.path.isdir(folder) else {}
            filename = files.get(package.lower() + '.int')
            if not filename:
                self.missing(package + '.int')
                continue
            parser = configparser.ConfigParser(interpolation=None, strict=False)
            parser.optionxform = str
            parser.read(os.path.join(folder, filename), encoding='latin1')
            for cls in classes:
                if parser.has_section(cls):
                    self.ui['strings'][package + '.' + cls] = {
                        k: v.strip('"') for k, v in parser.items(cls)}
        return self.ui

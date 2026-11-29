"""The MP killstreak attack dogs (codwaw-mpdogs): maps/mp/_dogs.gsc + animscripts/dog_*.gsc of common_mp.ff.

The nation pack (docs/nation_pack.md "Attack dogs") carries the two dog models as skinned soldiers in a CZAN chunk (CXAN layout, the
chunk the Nazi Zombies pack uses for its hellhounds; the nation pack's own CXAN holds the MP soldiers and is adopted by the weapon
pack, the CZAN is read by the nation pack itself): friendly dog = level.friendlyDogModel, enemy dog = level.enemyDogModel. The dog
skeleton is renamed DOG_PREFIX + name like the zombie pack's hellhounds (waw_zombies.DOG_PREFIX, same clip names where the clip exists),
the meshes are real kind-9 meshes with their textures in the nation pack's atlas.
"""
import re

DOG_PREFIX = "zd_"
DOG_MAX_PX = 256
DEFAULT_MODELS = ("german_shepherd", "german_shepherd_black")      # level.friendlyDogModel, level.enemyDogModel of _dogs.gsc init()

# (clip name, xanim, layer): the anims the dog animscripts play (setanimstate move_run / move_walk / move_start / move_stop,
# combat_attackidle(_bark / _growl), combat_attack_run, combat_attack_player(_close_range), death_*). Names = the zombie pack's hellhound
# clips where one exists. Append only (role = index).
DOG_CLIPS = (
    ("dog_run", "german_shepherd_run", 0), ("dog_walk", "german_shepherd_walk", 0),
    ("dog_attack", "german_shepherd_run_attack", 0), ("dog_attack_player", "german_shepherd_attack_player", 0),
    ("dog_miss", "german_shepherd_attack_player_miss", 0), ("dog_bark", "german_shepherd_attackidle_bark", 0),
    ("dog_idle", "german_shepherd_attackidle", 0), ("dog_growl", "german_shepherd_attackidle_growl", 0),
    ("dog_start", "german_shepherd_run_start", 0), ("dog_stop", "german_shepherd_run_stop", 0),
    ("dog_jump", "german_shepherd_run_jump_40", 0), ("dog_death_f", "german_shepherd_death_front", 0),
    ("dog_pain", "german_shepherd_run_pain", 0), ("dog_sit", "german_shepherd_sitting_idle", 0),
)
# sounds: the dog animscript notetracks (sound_dog_* -> anml_dog_*, sound_dogstep_run_<ground>), clientscripts/mp/_dogs.csc
# (movementStateSound barks, anml_dog_pain / death / lock, dog_gear_rattle_run*) and dog_combat.gsc (dog_neckbreak, melee_dog_hit*)
DOG_SOUND_ALIASES = ("anml_dog_attack_fence", "anml_dog_attack_jump", "anml_dog_attack_kill_player", "anml_dog_attack_miss", "anml_dog_bark",
                     "anml_dog_bark_attack_close", "anml_dog_bark_attack_mid", "anml_dog_bark_close", "anml_dog_death", "anml_dog_die_front",
                     "anml_dog_growl", "anml_dog_idle_look", "anml_dog_lock", "anml_dog_pain", "anml_dog_run_start",
                     "dog_gear_rattle_run", "dog_gear_rattle_run_enemy", "dog_gear_rattle_run_enemyteam", "dog_neckbreak",
                     "melee_dog_hit", "melee_dog_hit_other", "dogstep_run_default")
DOG_STEP_SURFACES = ("asphalt", "brick", "carpet", "concrete", "dirt", "foliage", "glass", "grass", "gravel", "metal", "mud", "paintedmetal",
                     "plaster", "rock", "sand", "water", "wood")
MODEL_RE = re.compile(r'\b(friendlyDogModel|enemyDogModel)\s*=\s*"(\w+)"')


def dog_clip(name):
    """bone_prefix for waw_body.build: every dog clip plays on the renamed dog skeleton"""
    return DOG_PREFIX if name.startswith("dog_") else ""


def sound_aliases():
    return DOG_SOUND_ALIASES + tuple("dogstep_run_" + s for s in DOG_STEP_SURFACES)


def dog_models(raw):
    """maps/mp/_dogs.gsc init: (friendly, enemy) model names (the enemy 'use_zombie_dog' branch is a dvar the MP game never sets: the
    else branch german_shepherd_black is the one read); DEFAULT_MODELS when the script is not in raw."""
    src = raw.get("maps/mp/_dogs.gsc", "")
    friendly = enemy = None
    for k, n in MODEL_RE.findall(src):
        if k == "friendlyDogModel" and friendly is None:
            friendly = n
        elif k == "enemyDogModel" and n != "zombie_wolf" and enemy is None:
            enemy = n
    return (friendly or DEFAULT_MODELS[0], enemy or DEFAULT_MODELS[1])

CARDS = {
    #AGE I 
    "Clay Pit": {
        "name": "Clay Pit",
        "age": 1,
        "color": "BROWN",
        "coin_cost": 1,
        "resource_cost": {},
        "effect": {"resources": [{'ORE': 1}, {'CLAY': 1}]},
        "chain_from": None,
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 1, 6: 1, 7: 1},
    },
    "Clay Pool": {
        "name": "Clay Pool",
        "age": 1,
        "color": "BROWN",
        "coin_cost": 0,
        "resource_cost": {},
        "effect": {"resources": [{'CLAY': 1}]},
        "chain_from": None,
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 2, 6: 2, 7: 2},
    },
    "Lumber Yard": {
        "name": "Lumber Yard",
        "age": 1,
        "color": "BROWN",
        "coin_cost": 0,
        "resource_cost": {},
        "effect": {"resources": [{'WOOD': 1}]},
        "chain_from": None,
        "chain_to": [],
        "copies": {3: 1, 4: 2, 5: 2, 6: 2, 7: 2},
    },
    "West Trading Post": {
        "name": "West Trading Post",
        "age": 1,
        "color": "YELLOW",
        "coin_cost": 0,
        "resource_cost": {},
        "effect": {"trade_discount": {"direction": "LEFT", "types": ["RAW"], "price": 1}},
        "chain_from": None,
        "chain_to": ["forum"],
        "copies": {3: 1, 4: 1, 5: 1, 6: 1, 7: 2},
    },
    "East Trading Post": {
        "name": "East Trading Post",
        "age": 1,
        "color": "YELLOW",
        "coin_cost": 0,
        "resource_cost": {},
        "effect": {"trade_discount": {"direction": "RIGHT", "types": ["RAW"], "price": 1}},
        "chain_from": None,
        "chain_to": ["forum"],
        "copies": {3: 1, 4: 1, 5: 1, 6: 1, 7: 2},
    },
    "Marketplace": {
        "name": "Marketplace",
        "age": 1,
        "color": "YELLOW",
        "coin_cost": 0,
        "resource_cost": {},
        "effect": {"trade_discount": {"direction": "BOTH", "types": ["MANUFACTURED"], "price": 1}},
        "chain_from": None,
        "chain_to": ["caravansery"],
        "copies": {3: 1, 4: 1, 5: 1, 6: 2, 7: 2},
    },
    "Altar": {
        "name": "Altar",
        "age": 1,
        "color": "BLUE",
        "coin_cost": 0,
        "resource_cost": {},
        "effect": {"vp": 2},
        "chain_from": None,
        "chain_to": ["temple"],
        "copies": {3: 1, 4: 1, 5: 2, 6: 2, 7: 2},
    },
    "Baths": {
        "name": "Baths",
        "age": 1,
        "color": "BLUE",
        "coin_cost": 0,
        "resource_cost": {"STONE": 1},
        "effect": {"vp": 2},
        "chain_from": None,
        "chain_to": ["temple"],
        "copies": {3: 1, 4: 1, 5: 2, 6: 2, 7: 2},
    },
    "Pawnshop": {
        "name": "Pawnshop",
        "age": 1,
        "color": "BLUE",
        "coin_cost": 0,
        "resource_cost": {},
        "effect": {"vp": 3},
        "chain_from": None,
        "chain_to": [],
        "copies": {3: 0, 4: 1, 5: 1, 6: 1, 7: 2},
    },
    "Theater": {
        "name": "Theater",
        "age": 1,
        "color": "BLUE",
        "coin_cost": 0,
        "resource_cost": {},
        "effect": {"vp": 2},
        "chain_from": None,
        "chain_to": ["statue"],
        "copies": {3: 1, 4: 1, 5: 1, 6: 2, 7: 2},
    },
    "Apothecary": {
        "name": "Apothecary",
        "age": 1,
        "color": "GREEN",
        "coin_cost": 0,
        "resource_cost": {"TEXTILE": 1},
        "effect": {"science": "COMPASS"},
        "chain_from": None,
        "chain_to": ["stables", "dispensary"],
        "copies": {3: 1, 4: 1, 5: 2, 6: 2, 7: 2},
    },
    "Scriptorium": {
        "name": "Scriptorium",
        "age": 1,
        "color": "GREEN",
        "coin_cost": 0,
        "resource_cost": {"PAPYRUS": 1},
        "effect": {"science": "TABLET"},
        "chain_from": None,
        "chain_to": ["courthouse", "library"],
        "copies": {3: 1, 4: 2, 5: 2, 6: 2, 7: 2},
    },
    "Workshop": {
        "name": "Workshop",
        "age": 1,
        "color": "GREEN",
        "coin_cost": 0,
        "resource_cost": {"GLASS": 1},
        "effect": {"science": "GEAR"},
        "chain_from": None,
        "chain_to": ["archery_range", "laboratory"],
        "copies": {3: 1, 4: 1, 5: 1, 6: 1, 7: 2},
    },
    "Barracks": {
        "name": "Barracks",
        "age": 1,
        "color": "RED",
        "coin_cost": 0,
        "resource_cost": {"ORE": 1},
        "effect": {"shields": 1},
        "chain_from": None,
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 2, 6: 2, 7: 2},
    },
    "Guard_tower": {
        "name": "Guard Tower",
        "age": 1,
        "color": "RED",
        "coin_cost": 0,
        "resource_cost": {"CLAY": 1},
        "effect": {"shields": 1},
        "chain_from": None,
        "chain_to": [],
        "copies": {3: 1, 4: 2, 5: 2, 6: 2, 7: 2},
    },
    "Stockade": {
        "name": "Stockade",
        "age": 1,
        "color": "RED",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 1},
        "effect": {"shields": 1},
        "chain_from": None,
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 1, 6: 1, 7: 2},
    },

    # AGE II
    "Brickyard": {
        "name": "Brickyard",
        "age": 2,
        "color": "BROWN",
        "coin_cost": 1,
        "resource_cost": {},
        "effect": {"resources": [{'CLAY': 2}]},
        "chain_from": [],
        "chain_to": [],
        "copies": {3: 1, 4: 2, 5: 2, 6: 2, 7: 2},
    },
    "Foundry": {
        "name": "Foundry",
        "age": 2,
        "color": "BROWN",
        "coin_cost": 1,
        "resource_cost": {},
        "effect": {"resources": [{'ORE': 2}]},
        "chain_from": [],
        "chain_to": [],
        "copies": {3: 1, 4: 2, 5: 2, 6: 2, 7: 2},
    },
    "Quarry": {
        "name": "Quarry",
        "age": 2,
        "color": "BROWN",
        "coin_cost": 1,
        "resource_cost": {},
        "effect": {"resources": [{'STONE': 2}]},
        "chain_from": [],
        "chain_to": [],
        "copies": {3: 1, 4: 2, 5: 2, 6: 2, 7: 2},
    },
    "Sawmill": {
        "name": "Sawmill",
        "age": 2,
        "color": "BROWN",
        "coin_cost": 1,
        "resource_cost": {},
        "effect": {"resources": [{'WOOD': 2}]},
        "chain_from": [],
        "chain_to": [],
        "copies": {3: 1, 4: 2, 5: 2, 6: 2, 7: 2},
    },
    "Glassworks": {
        "name": "Glassworks",
        "age": 2,
        "color": "GREY",
        "coin_cost": 0,
        "resource_cost": {},
        "effect": {"resources": [{'GLASS': 1}]},
        "chain_from": [],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 2, 6: 2, 7: 2},
    },
    "Loom": {
        "name": "Loom",
        "age": 2,
        "color": "GREY",
        "coin_cost": 0,
        "resource_cost": {},
        "effect": {"resources": [{'TEXTILE': 1}]},
        "chain_from": [],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 2, 6: 2, 7: 2},
    },
    "Press": {
        "name": "Press",
        "age": 2,
        "color": "GREY",
        "coin_cost": 0,
        "resource_cost": {},
        "effect": {"resources": [{'PAPYRUS': 1}]},
        "chain_from": [],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 2, 6: 2, 7: 2},
    },

    "Bazar": {
        "name": "Bazar",
        "age": 2,
        "color": "YELLOW",
        "coin_cost": 0,
        "resource_cost": {},
        "effect": {"coins_per_card": {"color": "GREY", "scope": "SELF_AND_NEIGHBORS", "coins": 2}},
        "chain_from": [],
        "chain_to": [],
        "copies": {3: 0, 4: 1, 5: 1, 6: 1, 7: 2},
    },
    "Caravansery": {
        "name": "Caravansery",
        "age": 2,
        "color": "YELLOW",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 2},
        "tradable": False,
        "effect": {"resources": [{'WOOD': 1}, {'STONE': 1}, {'ORE': 1}, {'CLAY': 1}]},
        "chain_from": ["Marketplace"],
        "chain_to": ["Lighthouse"],
        "copies": {3: 1, 4: 1, 5: 2, 6: 3, 7: 3},
    },
    "Forum": {
        "name": "Forum",
        "age": 2,
        "color": "YELLOW",
        "coin_cost": 0,
        "resource_cost": {"CLAY": 2},
        "tradable": False,
        "effect": {"resources": [{'GLASS': 1}, {'PAPYRUS': 1}, {'TEXTILE': 1}]},
        "chain_from": ["East Trading Post", "West Trading Post"],
        "chain_to": ["Haven"],
        "copies": {3: 1, 4: 1, 5: 1, 6: 2, 7: 3},
    },
    "Vineyard": {
        "name": "Vineyard",
        "age": 2,
        "color": "YELLOW",
        "coin_cost": 0,
        "resource_cost": {},
        "effect": {"coins_per_card": {"color": "BROWN", "scope": "SELF_AND_NEIGHBORS", "coins": 1}},
        "chain_from": [],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 1, 6: 2, 7: 2},
    },
    "Aqueduct": {
        "name": "Aqueduct",
        "age": 2,
        "color": "BLUE",
        "coin_cost": 0,
        "resource_cost": {"STONE": 3},
        "effect": {"vp": 5},
        "chain_from": ["Baths"],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 1, 6: 1, 7: 2},
    },
    "Courthouse": {
        "name": "Courthouse",
        "age": 2,
        "color": "BLUE",
        "coin_cost": 0,
        "resource_cost": {"CLAY": 2, "TEXTILE": 1},
        "effect": {"vp": 4},
        "chain_from": ["Scriptorium"],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 2, 6: 2, 7: 2},
    },
    "Statue": {
        "name": "Statue",
        "age": 2,
        "color": "BLUE",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 1, "ORE": 2},
        "effect": {"vp": 4},
        "chain_from": ["Theater"],
        "chain_to": ["Gardens"],
        "copies": {3: 1, 4: 1, 5: 1, 6: 1, 7: 2},
    },
    "Temple": {
        "name": "Temple",
        "age": 2,
        "color": "BLUE",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 1, "CLAY": 1, "GLASS": 1},
        "effect": {"vp": 3},
        "chain_from": ["Altar"],
        "chain_to": ["Pantheon"],
        "copies": {3: 1, 4: 1, 5: 1, 6: 2, 7: 2},
    },
    "Dispensary": {
        "name": "Dispensary",
        "age": 2,
        "color": "GREEN",
        "coin_cost": 0,
        "resource_cost": {"ORE": 2, "GLASS": 1},
        "effect": {"science": "COMPASS"},
        "chain_from": ["Apothecary"],
        "chain_to": ["Arena", "Lodge"],
        "copies": {3: 1, 4: 2, 5: 2, 6: 2, 7: 2},
    },
    "Laboratory": {
        "name": "Laboratory",
        "age": 2,
        "color": "GREEN",
        "coin_cost": 0,
        "resource_cost": {"CLAY": 2, "PAPYRUS": 1},
        "effect": {"science": "GEAR"},
        "chain_from": ["Workshop"],
        "chain_to": ["Siege Workshop", "Observatory"],
        "copies": {3: 1, 4: 1, 5: 2, 6: 2, 7: 2},
    },
    "Library": {
        "name": "Library",
        "age": 2,
        "color": "GREEN",
        "coin_cost": 0,
        "resource_cost": {"STONE": 2, "TEXTILE": 1},
        "effect": {"science": "TABLET"},
        "chain_from": ["Scriptorium"],
        "chain_to": ["Senate", "University"],
        "copies": {3: 1, 4: 1, 5: 1, 6: 2, 7: 2},
    },
    "School": {
        "name": "School",
        "age": 2,
        "color": "GREEN",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 1, "PAPYRUS": 1},
        "effect": {"science": "TABLET"},
        "chain_from": [],
        "chain_to": ["Academy", "Study"],
        "copies": {3: 1, 4: 1, 5: 1, 6: 1, 7: 2},
    },
    "Archery Range": {
        "name": "Archery Range",
        "age": 2,
        "color": "RED",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 2, "ORE": 1},
        "effect": {"shields": 2},
        "chain_from": ["Workshop"],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 1, 6: 2, 7: 2},
    },
    "Stables": {
        "name": "Stables",
        "age": 2,
        "color": "RED",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 1, "ORE": 1, "CLAY": 1},
        "effect": {"shields": 2},
        "chain_from": ["Apothecary"],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 2, 6: 2, 7: 2},
    },
    "Training Ground": {
        "name": "Training Ground",
        "age": 2,
        "color": "RED",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 1, "ORE": 2},
        "effect": {"shields": 2},
        "chain_from": [],
        "chain_to": ["Circus"],
        "copies": {3: 0, 4: 1, 5: 1, 6: 2, 7: 3},
    },
    "Walls": {
        "name": "Walls",
        "age": 2,
        "color": "RED",
        "coin_cost": 0,
        "resource_cost": {"STONE": 3},
        "effect": {"shields": 2},
        "chain_from": [],
        "chain_to": ["Fortifications"],
        "copies": {3: 1, 4: 1, 5: 1, 6: 1, 7: 2},
    },
    # AGE III
    "Arena": {
        "name": "Arena",
        "age": 3,
        "color": "YELLOW",
        "coin_cost": 0,
        "resource_cost": {"STONE": 2, "ORE": 1},
        "effect": {
            "coins_and_vp_per_wonder_stage": {
                "scope": "SELF",
                "coins": 3,
                "vp": 1,
            }
        },
        "chain_from": ["Dispensary"],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 2, 6: 2, 7: 3},
    },

    "Chamber of Commerce": {
        "name": "Chamber of Commerce",
        "age": 3,
        "color": "YELLOW",
        "coin_cost": 0,
        "resource_cost": {"CLAY": 2, "PAPYRUS": 1},
        "effect": {"coins_and_vp_per_card": {"color": "GREY", "scope": "SELF", "coins": 2, "vp": 2}},
        "chain_from": [],
        "chain_to": [],
        "copies": {3: 0, 4: 1, 5: 1, 6: 2, 7: 2},
    },
    "Haven": {
        "name": "Haven",
        "age": 3,
        "color": "YELLOW",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 1, "ORE": 1, "TEXTILE": 1},
        "effect": {"coins_and_vp_per_card": {"color": "BROWN", "scope": "SELF", "coins": 1, "vp": 1}},
        "chain_from": ["Forum"],
        "chain_to": [],
        "copies": {3: 1, 4: 2, 5: 2, 6: 2, 7: 2},
    },
    "Lighthouse": {
        "name": "Lighthouse",
        "age": 3,
        "color": "YELLOW",
        "coin_cost": 0,
        "resource_cost": {"STONE": 1, "GLASS": 1},
        "effect": {"coins_and_vp_per_card": {"color": "YELLOW", "scope": "SELF", "coins": 1, "vp": 1}},
        "chain_from": ["Caravansery"],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 1, 6: 2, 7: 2},
    },
    "Gardens": {
        "name": "Gardens",
        "age": 3,
        "color": "BLUE",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 1, "CLAY": 2},
        "effect": {"vp": 5},
        "chain_from": ["Statue"],
        "chain_to": [],
        "copies": {3: 1, 4: 2, 5: 2, 6: 2, 7: 2},
    },
    "Palace": {
        "name": "Palace",
        "age": 3,
        "color": "BLUE",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 1, "ORE": 1, "STONE": 1, "CLAY": 1, "GLASS": 1, "PAPYRUS": 1, "TEXTILE": 1},
        "effect": {"vp": 8},
        "chain_from": [],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 1, 6: 1, 7: 2},
    },
    "Pantheon": {
        "name": "Pantheon",
        "age": 3,
        "color": "BLUE",
        "coin_cost": 0,
        "resource_cost": {"ORE": 1, "CLAY": 2, "GLASS": 1, "PAPYRUS": 1, "TEXTILE": 1},
        "effect": {"vp": 7},
        "chain_from": ["Temple"],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 1, 6: 2, 7: 2},
    },
    "Senate": {
        "name": "Senate",
        "age": 3,
        "color": "BLUE",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 2, "ORE": 1, "STONE": 1},
        "effect": {"vp": 6},
        "chain_from": ["Library"],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 2, 6: 2, 7: 2},
    },
    "Town Hall": {
        "name": "Town Hall",
        "age": 3,
        "color": "BLUE",
        "coin_cost": 0,
        "resource_cost": {"ORE": 1, "STONE": 2, "GLASS": 1},
        "effect": {"vp": 6},
        "chain_from": [],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 2, 6: 3, 7: 3},
    },
    "Academy": {
        "name": "Academy",
        "age": 3,
        "color": "GREEN",
        "coin_cost": 0,
        "resource_cost": {"STONE": 3, "GLASS": 1},
        "effect": {"science": "COMPASS"},
        "chain_from": ["School"],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 1, 6: 1, 7: 2},
    },
    "Lodge": {
        "name": "Lodge",
        "age": 3,
        "color": "GREEN",
        "coin_cost": 0,
        "resource_cost": {"CLAY": 2, "PAPYRUS": 1, "TEXTILE": 1},
        "effect": {"science": "COMPASS"},
        "chain_from": ["Dispensary"],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 1, 6: 2, 7: 2},
    },
    "Observatory": {
        "name": "Observatory",
        "age": 3,
        "color": "GREEN",
        "coin_cost": 0,
        "resource_cost": {"ORE": 2, "GLASS": 1, "TEXTILE": 1},
        "effect": {"science": "GEAR"},
        "chain_from": ["Laboratory"],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 1, 6: 1, 7: 2},
    },
    "Study": {
        "name": "Study",
        "age": 3,
        "color": "GREEN",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 1, "PAPYRUS": 1, "TEXTILE": 1},
        "effect": {"science": "GEAR"},
        "chain_from": ["School"],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 2, 6: 2, 7: 2},
    },
    "University": {
        "name": "University",
        "age": 3,
        "color": "GREEN",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 2, "GLASS": 1, "PAPYRUS": 1},
        "effect": {"science": "TABLET"},
        "chain_from": ["Library"],
        "chain_to": [],
        "copies": {3: 1, 4: 2, 5: 2, 6: 2, 7: 2},
    },
    "Arsenal": {
        "name": "Arsenal",
        "age": 3,
        "color": "RED",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 2, "ORE": 1, "TEXTILE": 1},
        "effect": {"shields": 3},
        "chain_from": [],
        "chain_to": [],
        "copies": {3: 1, 4: 2, 5: 2, 6: 2, 7: 3},
    },
    "Circus": {
        "name": "Circus",
        "age": 3,
        "color": "RED",
        "coin_cost": 0,
        "resource_cost": {"ORE": 1, "STONE": 3},
        "effect": {"shields": 3},
        "chain_from": ["Training Ground"],
        "chain_to": [],
        "copies": {3: 0, 4: 1, 5: 2, 6: 3, 7: 3},
    },
    "Fortifications": {
        "name": "Fortifications",
        "age": 3,
        "color": "RED",
        "coin_cost": 0,
        "resource_cost": {"ORE": 3, "STONE": 1},
        "effect": {"shields": 3},
        "chain_from": ["Walls"],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 1, 6: 1, 7: 2},
    },
    "Siege Workshop": {
        "name": "Siege Workshop",
        "age": 3,
        "color": "RED",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 1, "CLAY": 3},
        "effect": {"shields": 3},
        "chain_from": ["Laboratory"],
        "chain_to": [],
        "copies": {3: 1, 4: 1, 5: 2, 6: 2, 7: 2},
    },
}


GUILD_CARDS = {
    "Builders Guild": {
        "name": "Builders Guild",
        "age": 3,
        "color": "PURPLE",
        "coin_cost": 0,
        "resource_cost": {"STONE": 2, "CLAY": 2, "GLASS": 1},
        "effect": {
            "vp_per_wonder_stage": {
                "scope": "SELF_AND_NEIGHBORS",
                "vp": 1
            }
        }
    },
    "Craftsmen Guild": {
        "name": "Craftsmen Guild",
        "age": 3,
        "color": "PURPLE",
        "coin_cost": 0,
        "resource_cost": {"ORE": 2, "STONE": 2},
        "effect": {
            "vp_per_card": {
                "colors": ["GREY"],
                "scope": "NEIGHBORS",
                "vp": 2
            }
        }
    },
    "Magistrates Guild": {
        "name": "Magistrates Guild",
        "age": 3,
        "color": "PURPLE",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 3, "STONE": 1, "TEXTILE": 1},
        "effect": {
            "vp_per_card": {
                "colors": ["BLUE"],
                "scope": "NEIGHBORS",
                "vp": 1
            }
        }
    },
    "Philosophers Guild": {
        "name": "Philosophers Guild",
        "age": 3,
        "color": "PURPLE",
        "coin_cost": 0,
        "resource_cost": {"CLAY": 3, "PAPYRUS": 1, "TEXTILE": 1},
        "effect": {
            "vp_per_card": {
                "colors": ["GREEN"],
                "scope": "NEIGHBORS",
                "vp": 1
            }
        }
    },
    "Scientists Guild": {
        "name": "Scientists Guild",
        "age": 3,
        "color": "PURPLE",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 2, "ORE": 2, "PAPYRUS": 1},
        "effect": {
            "science": "CHOICE"
        }
    },
    "Shipowners Guild": {
        "name": "Shipowners Guild",
        "age": 3,
        "color": "PURPLE",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 3, "GLASS": 1, "PAPYRUS": 1},
        "effect": {
            "vp_per_card": {
                "colors": ["BROWN", "GREY", "PURPLE"],
                "scope": "SELF",
                "vp": 1
            }
        }
    },
    "Spies Guild": {
        "name": "Spies Guild",
        "age": 3,
        "color": "PURPLE",
        "coin_cost": 0,
        "resource_cost": {"CLAY": 3, "GLASS": 1},
        "effect": {
            "vp_per_card": {
                "colors": ["RED"],
                "scope": "NEIGHBORS",
                "vp": 1
            }
        }
    },
    "Strategists Guild": {
        "name": "Strategists Guild",
        "age": 3,
        "color": "PURPLE",
        "coin_cost": 0,
        "resource_cost": {"ORE": 2, "STONE": 1, "TEXTILE": 1},
        "effect": {
            "vp_per_military_defeat_token": {
                "scope": "NEIGHBORS",
                "vp": 1
            }
        }
    },
    "Traders Guild": {
        "name": "Traders Guild",
        "age": 3,
        "color": "PURPLE",
        "coin_cost": 0,
        "resource_cost": {"GLASS": 1, "PAPYRUS": 1, "TEXTILE": 1},
        "effect": {
            "vp_per_card": {
                "colors": ["YELLOW"],
                "scope": "NEIGHBORS",
                "vp": 1
            }
        }
    },
    "Workers Guild": {
        "name": "Workers Guild",
        "age": 3,
        "color": "PURPLE",
        "coin_cost": 0,
        "resource_cost": {"WOOD": 1, "ORE": 2, "STONE": 1, "CLAY": 1},
        "effect": {
            "vp_per_card": {
                "colors": ["BROWN"],
                "scope": "NEIGHBORS",
                "vp": 1
            }
        }
    }
}

WONDER_BOARDS = {
  "Alexandria": {
    "name": "Alexandria",
    "starting_resource": "GLASS",
    "sides": {
      "A": {
        "stages": [
          {
            "stage": 1,
            "resource_cost": { "STONE": 2 },
            "effect": {
              "vp": 3
            }
          },
          {
            "stage": 2,
            "resource_cost": { "ORE": 2 },
            "effect": {
              "resource_choice": {
                "options": ["WOOD", "STONE", "ORE", "CLAY"],
                "quantity": 1,
                "tradeable": False
              }
            }
          },
          {
            "stage": 3,
            "resource_cost": { "GLASS": 2 },
            "effect": {
              "vp": 7
            }
          }
        ]
      },
      "B": {
        "stages": [
          {
            "stage": 1,
            "resource_cost": { "CLAY": 2 },
            "effect": {
              "resource_choice": {
                "options": ["WOOD", "STONE", "ORE", "CLAY"],
                "quantity": 1,
                "tradeable": False
              }
            }
          },
          {
            "stage": 2,
            "resource_cost": { "WOOD": 2 },
            "effect": {
              "resource_choice": {
                "options": ["GLASS", "PAPYRUS", "TEXTILE"],
                "quantity": 1,
                "tradeable": False
              }
            }
          },
          {
            "stage": 3,
            "resource_cost": { "STONE": 3 },
            "effect": {
              "vp": 7
            }
          }
        ]
      }
    }
  },
  "Babylon": {
    "name": "Babylon",
    "starting_resource": "CLAY",
    "sides": {
      "A": {
        "stages": [
          {
            "stage": 1,
            "resource_cost": { "CLAY": 2 },
            "effect": {
              "vp": 3
            }
          },
          {
            "stage": 2,
            "resource_cost": { "WOOD": 3 },
            "effect": {
              "science_choice": {
                "options": ["COMPASS", "GEAR", "TABLET"],
                "quantity": 1
              }
            }
          },
          {
            "stage": 3,
            "resource_cost": { "CLAY": 4 },
            "effect": {
              "vp": 7
            }
          }
        ]
      },
      "B": {
        "stages": [
          {
            "stage": 1,
            "resource_cost": { "CLAY": 1, "TEXTILE": 1 },
            "effect": {
              "vp": 3
            }
          },
          {
            "stage": 2,
            "resource_cost": { "WOOD": 2, "GLASS": 1 },
            "effect": {
              "play_last_card_free": True
            }
          },
          {
            "stage": 3,
            "resource_cost": { "CLAY": 3, "PAPYRUS": 1 },
            "effect": {
              "science_choice": {
                "options": ["COMPASS", "GEAR", "TABLET"],
                "quantity": 1
              }
            }
          }
        ]
      }
    }
  },
  "Ephesos": {
    "name": "Ephesos",
    "starting_resource": "PAPYRUS",
    "sides": {
      "A": {
        "stages": [
          {
            "stage": 1,
            "resource_cost": { "STONE": 2 },
            "effect": {
              "vp": 3
            }
          },
          {
            "stage": 2,
            "resource_cost": { "WOOD": 2 },
            "effect": {
              "coins": 9
            }
          },
          {
            "stage": 3,
            "resource_cost": { "PAPYRUS": 2 },
            "effect": {
              "vp": 7
            }
          }
        ]
      },
      "B": {
        "stages": [
          {
            "stage": 1,
            "resource_cost": { "STONE": 2 },
            "effect": {
              "vp": 2,
              "coins": 4
            }
          },
          {
            "stage": 2,
            "resource_cost": { "WOOD": 2 },
            "effect": {
              "vp": 3,
              "coins": 4
            }
          },
          {
            "stage": 3,
            "resource_cost": { "GLASS": 1, "PAPYRUS": 1, "TEXTILE": 1 },
            "effect": {
              "vp": 5,
              "coins": 4
            }
          }
        ]
      }
    }
  },
  "Gizah": {
    "name": "Gizah",
    "starting_resource": "STONE",
    "sides": {
      "A": {
        "stages": [
          {
            "stage": 1,
            "resource_cost": { "STONE": 2 },
            "effect": {
              "vp": 3
            }
          },
          {
            "stage": 2,
            "resource_cost": { "WOOD": 3 },
            "effect": {
              "vp": 5
            }
          },
          {
            "stage": 3,
            "resource_cost": { "STONE": 4 },
            "effect": {
              "vp": 7
            }
          }
        ]
      },
      "B": {
        "stages": [
          {
            "stage": 1,
            "resource_cost": { "WOOD": 2 },
            "effect": {
              "vp": 3
            }
          },
          {
            "stage": 2,
            "resource_cost": { "STONE": 3 },
            "effect": {
              "vp": 5
            }
          },
          {
            "stage": 3,
            "resource_cost": { "CLAY": 3 },
            "effect": {
              "vp": 5
            }
          },
          {
            "stage": 4,
            "resource_cost": { "STONE": 4, "PAPYRUS": 1 },
            "effect": {
              "vp": 7
            }
          }
        ]
      }
    }
  },
  "Halikarnassus": {
    "name": "Halikarnassus",
    "starting_resource": "TEXTILE",
    "sides": {
      "A": {
        "stages": [
          {
            "stage": 1,
            "resource_cost": { "CLAY": 2 },
            "effect": {
              "vp": 3
            }
          },
          {
            "stage": 2,
            "resource_cost": { "ORE": 3 },
            "effect": {
              "build_from_discard_free": True
            }
          },
          {
            "stage": 3,
            "resource_cost": { "TEXTILE": 2 },
            "effect": {
              "vp": 7
            }
          }
        ]
      },
      "B": {
        "stages": [
          {
            "stage": 1,
            "resource_cost": { "ORE": 2 },
            "effect": {
              "vp": 2,
              "build_from_discard_free": True
            }
          },
          {
            "stage": 2,
            "resource_cost": { "CLAY": 3 },
            "effect": {
              "vp": 1,
              "build_from_discard_free": True
            }
          },
          {
            "stage": 3,
            "resource_cost": { "GLASS": 1, "PAPYRUS": 1, "TEXTILE": 1 },
            "effect": {
              "build_from_discard_free": True
            }
          }
        ]
      }
    }
  },
  "Olympia": {
    "name": "Olympia",
    "starting_resource": "WOOD",
    "sides": {
      "A": {
        "stages": [
          {
            "stage": 1,
            "resource_cost": { "WOOD": 2 },
            "effect": {
              "vp": 3
            }
          },
          {
            "stage": 2,
            "resource_cost": { "STONE": 2 },
            "effect": {
              "build_free_per_age": 1
            }
          },
          {
            "stage": 3,
            "resource_cost": { "ORE": 2 },
            "effect": {
              "vp": 7
            }
          }
        ]
      },
      "B": {
        "stages": [
          {
            "stage": 1,
            "resource_cost": { "WOOD": 2 },
            "effect": {
              "trade_discount": {
                "resources": ["WOOD", "ORE", "STONE", "CLAY"],
                "scope": "NEIGHBORS",
                "cost": 1
              }
            }
          },
          {
            "stage": 2,
            "resource_cost": { "STONE": 2 },
            "effect": {
              "vp": 5
            }
          },
          {
            "stage": 3,
            "resource_cost": { "ORE": 2, "TEXTILE": 1 },
            "effect": {
              "copy_guild": {
                "scope": "NEIGHBORS",
                "quantity": 1
              }
            }
          }
        ]
      }
    }
  },
  "Rhodos": {
    "name": "Rhodos",
    "starting_resource": "ORE",
    "sides": {
      "A": {
        "stages": [
          {
            "stage": 1,
            "resource_cost": { "WOOD": 2 },
            "effect": {
              "vp": 3
            }
          },
          {
            "stage": 2,
            "resource_cost": { "CLAY": 3 },
            "effect": {
              "shields": 2
            }
          },
          {
            "stage": 3,
            "resource_cost": { "ORE": 4 },
            "effect": {
              "vp": 7
            }
          }
        ]
      },
      "B": {
        "stages": [
          {
            "stage": 1,
            "resource_cost": { "STONE": 3 },
            "effect": {
              "vp": 3,
              "shields": 1,
              "coins": 3
            }
          },
          {
            "stage": 2,
            "resource_cost": { "ORE": 4 },
            "effect": {
              "vp": 4,
              "shields": 1,
              "coins": 4
            }
          }
        ]
      }
    }
  }
}

def get_card(card_id: str) -> dict:
    return CARDS[card_id]


def build_age_deck(age: int, num_players: int) -> list[str]:
    """Returns all card_ids (with duplicates) for the given Age and player count (3-7)."""
    deck = []
    for card_id, data in CARDS.items():
        if data["age"] == age:
            count = data["copies"].get(num_players, 0)
            deck.extend([card_id] * count)
    return deck

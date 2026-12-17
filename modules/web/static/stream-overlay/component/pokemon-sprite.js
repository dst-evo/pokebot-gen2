import {eggSpritePath, speciesSpritePath} from "../helper.js";

const spriteAnimationLengths = {
    Bulbasaur: 1.171989,
    Ivysaur: 0.669708,
    Venusaur: 1.691013,
    Charmander: 1.238960,
    Charmeleon: 1.423130,
    Charizard: 1.004562,
    Squirtle: 1.138504,
    Wartortle: 1.540329,
    Blastoise: 0.971077,
    Caterpie: 0.937592,
    Metapod: 0.803650,
    Butterfree: 1.071533,
    Weedle: 1.205475,
    Kakuna: 0.602737,
    Beedrill: 1.473358,
    Pidgey: 1.038048,
    Pidgeotto: 1.590557,
    Pidgeot: 1.138504,
    Rattata: 0.937592,
    Raticate: 0.669708,
    Spearow: 1.791470,
    Fearow: 1.238960,
    Ekans: 1.255703,
    Arbok: 2.076096,
    Pikachu: 1.356159,
    Raichu: 1.105019,
    Sandshrew: 1.406387,
    Sandslash: 1.238960,
    Nidoran_f: 0.887363,
    Nidorina: 1.238960,
    Nidoqueen: 1.255703,
    Nidoran_m: 1.171989,
    Nidorino: 1.640785,
    Nidoking: 1.105019,
    Clefairy: 0.803650,
    Clefable: 0.569252,
    Vulpix: 0.971077,
    Ninetales: 1.222218,
    Jigglypuff: 1.305931,
    Wigglytuff: 0.937592,
    Zubat: 1.171989,
    Golbat: 1.540329,
    Oddish: 1.423130,
    Gloom: 1.540329,
    Vileplume: 1.105019,
    Paras: 1.071533,
    Parasect: 1.942154,
    Venonat: 1.339417,
    Venomoth: 1.205475,
    Diglett: 0.636223,
    Dugtrio: 1.958897,
    Meowth: 1.339417,
    Persian: 1.640785,
    Psyduck: 1.540329,
    Golduck: 2.025867,
    Mankey: 1.205475,
    Primeape: 1.841698,
    Growlithe: 1.406387,
    Arcanine: 1.255703,
    Poliwag: 1.138504,
    Poliwhirl: 1.138504,
    Poliwrath: 1.138504,
    Abra: 1.406387,
    Kadabra: 1.138504,
    Alakazam: 1.490101,
    Machop: 1.372902,
    Machoke: 1.038048,
    Machamp: 1.506844,
    Bellsprout: 1.741241,
    Weepinbell: 0.703194,
    Victreebel: 1.088276,
    Tentacool: 0.669708,
    Tentacruel: 1.406387,
    Geodude: 1.105019,
    Graveler: 1.540329,
    Golem: 1.038048,
    Ponyta: 1.071533,
    Rapidash: 2.963459,
    Slowpoke: 0.719936,
    Slowbro: 2.277008,
    Magnemite: 1.071533,
    Magneton: 1.138504,
    Farfetch_d: 0.535767,
    Doduo: 1.674271,
    Dodrio: 0.652966,
    Seel: 1.305931,
    Dewgong: 0.837135,
    Grimer: 0.870621,
    Muk: 0.803650,
    Shellder: 0.703194,
    Cloyster: 0.753422,
    Gastly: 1.473358,
    Haunter: 1.406387,
    Gengar: 1.958897,
    Onix: 1.808212,
    Drowzee: 0.954334,
    Hypno: 1.506844,
    Krabby: 1.071533,
    Kingler: 1.607300,
    Voltorb: 0.602737,
    Electrode: 0.753422,
    Exeggcute: 1.138504,
    Exeggutor: 0.954334,
    Cubone: 1.573814,
    Marowak: 1.171989,
    Hitmonlee: 1.506844,
    Hitmonchan: 2.126324,
    Lickitung: 0.669708,
    Koffing: 0.937592,
    Weezing: 1.255703,
    Rhyhorn: 0.971077,
    Rhydon: 2.109581,
    Chansey: 0.803650,
    Tangela: 1.171989,
    Kangaskhan: 1.573814,
    Horsea: 0.971077,
    Seadra: 1.004562,
    Goldeen: 2.377464,
    Seaking: 1.808212,
    Staryu: 0.937592,
    Starmie: 1.238960,
    "Mr. Mime": 1.573814,
    Scyther: 1.423130,
    Jynx: 2.143066,
    Electabuzz: 0.602737,
    Magmar: 0.971077,
    Pinsir: 1.138504,
    Tauros: 2.193295,
    Magikarp: 1.004562,
    Gyarados: 0.736679,
    Lapras: 1.272446,
    Ditto: 1.406387,
    Eevee: 0.837135,
    Vaporeon: 1.071533,
    Jolteon: 1.590557,
    Flareon: 0.971077,
    Porygon: 0.920849,
    Omanyte: 0.636223,
    Omastar: 0.937592,
    Kabuto: 0.770164,
    Kabutops: 1.423130,
    Aerodactyl: 1.473358,
    Snorlax: 1.908669,
    Articuno: 1.339417,
    Zapdos: 1.171989,
    Moltres: 1.908669,
    Dratini: 0.770164,
    Dragonair: 1.071533,
    Dragonite: 2.611862,
    Mewtwo: 1.088276,
    Mew: 2.913231,
    Chikorita: 1.004562,
    Bayleef: 0.636223,
    Meganium: 1.506844,
    Cyndaquil: 0.853878,
    Quilava: 1.238960,
    Typhlosion: 1.138504,
    Totodile: 2.009125,
    Croconaw: 1.255703,
    Feraligatr: 1.305931,
    Sentret: 1.004562,
    Furret: 1.171989,
    Hoothoot: 1.121761,
    Noctowl: 1.741241,
    Ledyba: 0.870621,
    Ledian: 1.071533,
    Spinarak: 0.652966,
    Ariados: 1.205475,
    Crobat: 1.004562,
    Chinchou: 0.853878,
    Lanturn: 0.937592,
    Pichu: 0.803650,
    Cleffa: 0.502281,
    Igglybuff: 0.535767,
    Togepi: 0.937592,
    Togetic: 0.904106,
    Natu: 0.920849,
    Xatu: 1.473358,
    Mareep: 0.736679,
    Flaaffy: 0.736679,
    Ampharos: 0.971077,
    Bellossom: 1.506844,
    Marill: 1.942154,
    Azumarill: 0.803650,
    Sudowoodo: 1.339417,
    Politoed: 1.038048,
    Hoppip: 1.004562,
    Skiploom: 0.703194,
    Jumpluff: 0.452053,
    Aipom: 1.205475,
    Sunkern: 0.803650,
    Sunflora: 0.569252,
    Yanma: 0.837135,
    Wooper: 0.803650,
    Quagsire: 0.652966,
    Espeon: 1.272446,
    Umbreon: 1.657528,
    Murkrow: 0.920849,
    Slowking: 2.059353,
    Misdreavus: 0.736679,
    "Unown (A)": 1.875183,
    "Unown (B)": 0.937592,
    "Unown (C)": 0.519024,
    "Unown (D)": 1.205475,
    "Unown (E)": 0.435310,
    "Unown (F)": 1.272446,
    "Unown (G)": 0.602737,
    "Unown (H)": 0.585995,
    "Unown (I)": 0.736679,
    "Unown (J)": 0.669708,
    "Unown (K)": 0.937592,
    "Unown (L)": 1.540329,
    "Unown (M)": 0.569252,
    "Unown (N)": 1.071533,
    "Unown (O)": 1.171989,
    "Unown (P)": 0.870621,
    "Unown (Q)": 0.669708,
    "Unown (R)": 0.937592,
    "Unown (S)": 1.171989,
    "Unown (T)": 0.669708,
    "Unown (U)": 0.736679,
    "Unown (V)": 0.669708,
    "Unown (W)": 0.703194,
    "Unown (X)": 0.602737,
    "Unown (Y)": 1.105019,
    "Unown (Z)": 0.519024,
    Wobbuffet: 0.619480,
    Girafarig: 1.322674,
    Pineco: 0.401825,
    Forretress: 1.456615,
    Dunsparce: 0.904106,
    Gligar: 0.585995,
    Steelix: 1.238960,
    Snubbull: 1.640785,
    Granbull: 1.272446,
    Qwilfish: 1.155247,
    Scizor: 1.674271,
    Shuckle: 0.887363,
    Heracross: 0.736679,
    Sneasel: 0.569252,
    Teddiursa: 2.009125,
    Ursaring: 1.757984,
    Slugma: 1.406387,
    Magcargo: 1.004562,
    Swinub: 1.004562,
    Piloswine: 0.669708,
    Corsola: 1.205475,
    Remoraid: 0.418568,
    Octillery: 1.272446,
    Delibird: 1.222218,
    Mantine: 1.757984,
    Skarmory: 1.038048,
    Houndour: 0.485538,
    Houndoom: 1.054790,
    Kingdra: 1.406387,
    Phanpy: 0.669708,
    Donphan: 0.803650,
    Porygon2: 0.669708,
    Stantler: 1.439873,
    Smeargle: 0.703194,
    Tyrogue: 0.870621,
    Hitmontop: 1.774727,
    Smoochum: 0.636223,
    Elekid: 1.222218,
    Magby: 0.971077,
    Miltank: 0.853878,
    Blissey: 0.904106,
    Raikou: 1.188732,
    Entei: 0.937592,
    Suicune: 1.238960,
    Larvitar: 1.004562,
    Pupitar: 0.820393,
    Tyranitar: 1.808212,
    Lugia: 1.255703,
    "Ho-Oh": 1.540329,
    Celebi: 1.339417,
    Egg: 0.535767,
};

export default class PokemonSprite extends HTMLElement {
    static observedAttributes = ["species", "shiny", "cropped", "continuously-animated"];

    constructor() {
        super();
        /** @type {HTMLImageElement | null} */
        this.sprite = null;
        this.shiny = false;
        this.antiShiny = false;
        this.cropped = false;
        this.continuouslyAnimated = false;
        this.species = null;
        this.animationTimeout = null;
    }

    animate() {
        if (this.continuouslyAnimated) {
            console.error(`Cannot animate sprite of '${this.species}' because it is already continuously animated.`);
            return;
        }

        if (this.cropped) {
            console.error(`Cannot animate sprite of '${this.species}' because it is cropped.`);
            return;
        }

        if (this.animationTimeout) {
            return;
        }

        let spriteType;
        if (this.shiny) {
            spriteType = "shiny";
        } else if (this.antiShiny) {
            spriteType = "anti-shiny";
        } else {
            spriteType = "normal";
        }

        const spritePath = this.species !== "Egg"
            ? speciesSpritePath(this.species, spriteType, true)
            : eggSpritePath(true);
        this.sprite.src = spritePath;
        const fileNameWithoutExtension = spritePath.substring(spritePath.lastIndexOf("/") + 1, spritePath.lastIndexOf("."))

        this.animationTimeout = window.setTimeout(
            () => {
                this.sprite.src = this.species !== "Egg"
                    ? speciesSpritePath(this.species, spriteType, false)
                    : eggSpritePath(false);
                this.animationTimeout = null;
            },
            spriteAnimationLengths[fileNameWithoutExtension] * 1000);
    }

    attributeChangedCallback(name, oldValue, newValue) {
        if (name === "shiny") {
            if (newValue === "anti") {
                this.shiny = false;
                this.antiShiny = true;
            } else if (newValue !== null && newValue !== "no" && newValue !== "false") {
                this.shiny = true;
                this.antiShiny = false;
            } else {
                this.shiny = false;
                this.antiShiny = false;
            }
        }

        if (name === "cropped") {
            this.cropped = newValue !== null;
        }

        if (name === "continuously-animated") {
            this.continuouslyAnimated = newValue !== null;
        }

        if (name === "species") {
            this.species = newValue ? newValue : null;
        }

        let type = "normal";
        if (this.shiny) {
            type = "shiny";
        } else if (this.antiShiny) {
            type = "anti-shiny";
        }
        if (this.cropped && !this.continuouslyAnimated && !this.antiShiny) {
            type += "-cropped";
        }

        let src = "";
        if (this.species === "Egg") {
            src = eggSpritePath(this.continuouslyAnimated);
        } else if (this.species) {
            src = speciesSpritePath(this.species, type, this.continuouslyAnimated);
        }

        if (!this.species && this.sprite) {
            this.sprite.remove();
            this.sprite = null;
            return;
        } else if (this.species && !this.sprite) {
            this.sprite = document.createElement("img");
            this.append(this.sprite);
        }

        if (this.sprite.src !== src) {
            this.sprite.src = src;
            this.sprite.alt = this.species;
        }
    }
}

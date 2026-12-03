# Генератор 100 элементов для игры «Merge» и рецептов.
import json, os

E = [
 ('water','Вода','💧',None), ('fire','Огонь','🔥',None),
 ('earth','Земля','🌍',None), ('air','Воздух','💨',None),
 ('steam','Пар','♨️',('water','fire')), ('sea','Море','🌊',('water','water')),
 ('mud','Грязь','🟤',('water','earth')), ('rain','Дождь','🌧️',('water','air')),
 ('energy','Энергия','⚡',('fire','fire')), ('lava','Лава','🌋',('fire','earth')),
 ('smoke','Дым','🌫️',('fire','air')), ('mountain','Гора','⛰️',('earth','earth')),
 ('dust','Пыль','🟫',('earth','air')), ('wind','Ветер','🌬️',('air','air')),
 # далее рецепты подберутся автоматически из уже открытых элементов
 ('cloud','Облако','☁️',None), ('stone','Камень','🪨',None), ('sand','Песок','🏖️',None),
 ('plant','Растение','🌱',None), ('metal','Металл','⚙️',None), ('glass','Стекло','🪟',None),
 ('brick','Кирпич','🧱',None), ('tree','Дерево','🌳',None), ('life','Жизнь','🧬',None),
 ('animal','Животное','🐾',None), ('fish','Рыба','🐟',None), ('bird','Птица','🐦',None),
 ('insect','Насекомое','🐛',None), ('human','Человек','🧑',None), ('ash','Пепел','🌑',None),
 ('coal','Уголь','⬛',None), ('ice','Лёд','🧊',None), ('snow','Снег','❄️',None),
 ('storm','Гроза','⛈️',None), ('lightning','Молния','⚡',None), ('sun','Солнце','☀️',None),
 ('rainbow','Радуга','🌈',None), ('moon','Луна','🌙',None), ('star','Звезда','⭐',None),
 ('sky','Небо','🌌',None), ('space','Космос','🚀',None), ('planet','Планета','🪐',None),
 ('volcano','Вулкан','🌋',None), ('geyser','Гейзер','⛲',None), ('river','Река','🏞️',None),
 ('lake','Озеро','🏞️',None), ('ocean','Океан','🌊',None), ('wave','Волна','🌊',None),
 ('beach','Пляж','🏖️',None), ('shell','Ракушка','🐚',None), ('coral','Коралл','🪸',None),
 ('algae','Водоросли','🌿',None), ('flower','Цветок','🌸',None), ('seed','Семя','🌰',None),
 ('fruit','Фрукт','🍎',None), ('apple','Яблоко','🍎',None), ('forest','Лес','🌲',None),
 ('grass','Трава','🌿',None), ('moss','Мох','🍀',None), ('mushroom','Гриб','🍄',None),
 ('log','Бревно','🪵',None), ('paper','Бумага','📄',None), ('book','Книга','📖',None),
 ('pen','Ручка','🖊️',None), ('ink','Чернила','🖋️',None), ('paint','Краска','🎨',None),
 ('thread','Нить','🧵',None), ('cloth','Ткань','🧵',None), ('rope','Канат','🪢',None),
 ('basket','Корзина','🧺',None), ('wall','Стена','🧱',None), ('roof','Крыша','🏠',None),
 ('house','Дом','🏠',None), ('door','Дверь','🚪',None), ('table','Стол','🪑',None),
 ('chair','Стул','🪑',None), ('bed','Кровать','🛏️',None), ('lamp','Лампа','💡',None),
 ('machine','Машина','⚙️',None), ('wheel','Колесо','🛞',None), ('engine','Двигатель','🔧',None),
 ('car','Автомобиль','🚗',None), ('train','Поезд','🚆',None), ('plane','Самолёт','✈️',None),
 ('ship','Корабль','🚢',None), ('bicycle','Велосипед','🚲',None), ('road','Дорога','🛣️',None),
 ('bridge','Мост','🌉',None), ('city','Город','🏙️',None), ('village','Деревня','🏘️',None),
 ('field','Поле','🌾',None), ('farm','Ферма','🚜',None), ('wheat','Пшеница','🌾',None),
 ('bread','Хлеб','🍞',None), ('food','Еда','🍲',None), ('soup','Суп','🍲',None),
 ('salt','Соль','🧂',None), ('sugar','Сахар','🍬',None), ('spice','Пряность','🌶️',None),
 ('drink','Напиток','🥤',None), ('tea','Чай','🍵',None), ('coffee','Кофе','☕',None),
 ('milk','Молоко','🥛',None), ('cheese','Сыр','🧀',None), ('egg','Яйцо','🥚',None),
 ('meat','Мясо','🥩',None), ('honey','Мёд','🍯',None), ('bee','Пчела','🐝',None),
 ('butter','Масло','🧈',None), ('cake','Торт','🎂',None), ('party','Праздник','🎉',None),
 ('music','Музыка','🎵',None), ('instrument','Инструмент','🎸',None), ('art','Искусство','🎨',None),
 ('science','Наука','🔬',None), ('knowledge','Знания','📚',None), ('time','Время','⏳',None),
 ('clock','Часы','⏰',None), ('magic','Магия','✨',None), ('dragon','Дракон','🐉',None),
 ('phoenix','Феникс','🐦',None), ('unicorn','Единорог','🦄',None), ('gold','Золото','🥇',None),
 ('silver','Серебро','🥈',None), ('diamond','Алмаз','💎',None), ('crystal','Кристалл','🔮',None),
 ('treasure','Сокровище','💰',None), ('money','Деньги','💰',None), ('coin','Монета','🪙',None),
 ('king','Король','👑',None), ('castle','Замок','🏰',None), ('sword','Меч','⚔️',None),
 ('shield','Щит','🛡️',None), ('love','Любовь','❤️',None), ('friend','Друг','🤝',None),
 ('family','Семья','👨',None), ('child','Ребёнок','🧒',None), ('dream','Мечта','💭',None),
 ('soul','Душа','👻',None), ('ghost','Привидение','👻',None), ('death','Смерть','💀',None),
]

E = E[:100]

RECIPES = {
 'cloud':('steam','air'), 'stone':('lava','water'), 'sand':('stone','wind'),
 'plant':('mud','rain'), 'metal':('stone','fire'), 'glass':('sand','fire'),
 'brick':('mud','fire'), 'tree':('plant','earth'), 'life':('energy','mud'),
 'animal':('life','earth'), 'fish':('life','sea'), 'bird':('life','air'),
 'insect':('life','plant'), 'human':('life','energy'), 'ash':('fire','plant'),
 'coal':('tree','fire'), 'ice':('rain','wind'), 'snow':('ice','cloud'),
 'storm':('cloud','energy'), 'lightning':('storm','energy'), 'sun':('energy','fire'),
 'rainbow':('rain','sun'), 'moon':('stone','sun'), 'star':('energy','sun'),
 'sky':('air','cloud'), 'space':('sky','star'), 'planet':('space','stone'),
 'volcano':('mountain','lava'), 'geyser':('volcano','water'), 'river':('mountain','rain'),
 'lake':('river','earth'), 'ocean':('lake','sea'), 'wave':('ocean','wind'),
 'beach':('ocean','sand'), 'shell':('beach','life'), 'coral':('sea','plant'),
 'algae':('sea','mud'), 'flower':('plant','rain'), 'seed':('flower','earth'),
 'fruit':('tree','rain'), 'apple':('fruit','tree'), 'forest':('tree','tree'),
 'grass':('seed','earth'), 'moss':('stone','plant'), 'mushroom':('plant','mud'),
 'log':('tree','metal'), 'paper':('log','water'), 'book':('paper','tree'),
 'pen':('metal','paper'), 'ink':('water','ash'), 'paint':('dust','water'),
 'thread':('plant','wind'), 'cloth':('thread','thread'), 'rope':('thread','log'),
 'basket':('rope','log'), 'wall':('brick','brick'), 'roof':('log','stone'),
 'house':('wall','roof'), 'door':('log','metal'), 'table':('log','log'),
 'chair':('log','brick'), 'bed':('cloth','log'), 'lamp':('energy','glass'),
 'machine':('metal','energy'), 'wheel':('metal','wind'), 'engine':('machine','fire'),
 'car':('engine','wheel'), 'train':('car','metal'), 'plane':('car','air'),
 'ship':('log','sea'), 'bicycle':('wheel','wheel'), 'road':('stone','sand'),
 'bridge':('road','water'), 'city':('house','house'), 'village':('house','tree'),
 'field':('grass','earth'), 'farm':('field','house'), 'wheat':('field','sun'),
 'bread':('wheat','fire'), 'food':('bread','water'), 'soup':('food','fire'),
 'salt':('sea','sun'), 'sugar':('plant','sun'), 'spice':('flower','fire'),
 'drink':('water','fruit'), 'tea':('drink','plant')
}

used = set()
elements = []
for eid, name, emoji, recipe in E:
    if recipe is None: recipe = RECIPES.get(eid)
    if recipe: used.add(tuple(sorted(recipe)))
    elements.append({'id':eid,'name':name,'emoji':emoji,'recipe':list(recipe) if recipe else None})

# проверка: рецепты не дублируются и используют только предыдущие элементы
ids = [x['id'] for x in elements]
for n, el in enumerate(elements):
    if not el['recipe']: continue
    for r in el['recipe']:
        assert r in ids[:n], (el['id'], r, 'ingredient not discovered yet')
    key = tuple(sorted(el['recipe']))
    assert key in used

os.makedirs('data', exist_ok=True)
with open('data/elements.json','w',encoding='utf-8') as f:
    json.dump({'elements':elements}, f, ensure_ascii=False, indent=2)
print('elements:', len(elements), 'recipes:', len(used))

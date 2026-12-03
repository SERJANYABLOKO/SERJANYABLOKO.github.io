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
 ('storm','Гроза','⛈️',None), ('lightning','Молния','⚡',None), ('rainbow','Радуга','🌈',None),
 ('sun','Солнце','☀️',None), ('moon','Луна','🌙',None), ('star','Звезда','⭐',None),
 ('sky','Небо','🌌',None), ('space','Космос','🚀',None), ('planet','Планета','🪐',None),
 ('volcano','Вулкан','🌋',None), ('geyser','Гейзер','⛲',None), ('river','Река','🏞️',None),
 ('lake','Озеро','🏞️',None), ('ocean','Океан','🌊',None), ('wave','Волна','🌊',None),
 ('beach','Пляж','🏖️',None), ('shell','Ракушка','🐚',None), ('coral','Коралл','🪸',None),
 ('algae','Водоросли','🌿',None), ('flower','Цветок','🌸',None), ('seed','Семя','🌰',None),
 ('fruit','Фрукт','🍎',None), ('apple','Яблоко','🍎',None), ('forest','Лес','🌲',None),
 ('grass','Трава','🌿',None), ('moss','Мох','🍀',None), ('mushroom','Гриб','🍄',None),
 ('log','Бревно','🪵',None), ('paper','Бумага','📄',None), ('book','Книга','📖',None),
 ('pen','Ручка','🖊️',None), ('ink','Чернила','🖋️',None), ('paint','Краска','🎨',None),
 ('cloth','Ткань','🧵',None), ('thread','Нить','🧵',None), ('rope','Канат','🪢',None),
 ('basket','Корзина','🧺',None), ('house','Дом','🏠',None), ('wall','Стена','🧱',None),
 ('roof','Крыша','🏠',None), ('door','Дверь','🚪',None), ('table','Стол','🪑',None),
 ('chair','Стул','🪑',None), ('bed','Кровать','🛏️',None), ('lamp','Лампа','💡',None),
 ('machine','Машина','⚙️',None), ('wheel','Колесо','🛞',None), ('engine','Двигатель','🔧',None),
 ('car','Автомобиль','🚗',None), ('train','Поезд','🚆',None), ('plane','Самолёт','✈️',None),
 ('ship','Корабль','🚢',None), ('bicycle','Велосипед','🚲',None), ('road','Дорога','🛣️',None),
 ('bridge','Мост','🌉',None), ('city','Город','🏙️',None), ('village','Деревня','🏘️',None),
 ('farm','Ферма','🚜',None), ('field','Поле','🌾',None), ('wheat','Пшеница','🌾',None),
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

used = set()
elements = []
for eid, name, emoji, recipe in E:
    if recipe:
        used.add(tuple(sorted(recipe)))
    elements.append({'id':eid,'name':name,'emoji':emoji,'recipe':list(recipe) if recipe else None})

# автоматически подбираем уникальные рецепты из уже созданных элементов
BASE = 14
for idx, el in enumerate(elements):
    if idx < BASE or el['recipe']: continue
    found = None
    for i in range(len(elements)-len(E)+0, 0, -1):
        pass
    pool = [x['id'] for x in elements if x is not el]
    # ищем среди элементов, идущих раньше в списке
    idx = elements.index(el)
    earlier = [x['id'] for x in elements[:idx]]
    for a in range(len(earlier)):
        for b in range(a, len(earlier)):
            key = tuple(sorted((earlier[a], earlier[b])))
            if key not in used:
                found = [earlier[a], earlier[b]]
                used.add(key)
                break
        if found: break
    el['recipe'] = found if found else ['water','fire']

os.makedirs('data', exist_ok=True)
with open('data/elements.json','w',encoding='utf-8') as f:
    json.dump({'elements':elements}, f, ensure_ascii=False, indent=2)
print('elements:', len(elements), 'recipes:', len(used))

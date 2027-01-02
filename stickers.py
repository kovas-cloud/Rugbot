"""The Reaper sticker pack: the drawings, and putting them on Telegram."""
import asyncio
import logging

from aiogram import Bot, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import BufferedInputFile, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb, InputSticker, Message

log = logging.getLogger("stickers")
router = Router()
SORRY = 3  # the sticker that answers /punish
lock = asyncio.Lock()
pack: list[str] = []  # file ids, once the pack is on Telegram
link = ""

PARTS = """<defs><g id="robe">
<path d="M500 165C610 215 735 345 752 535C760 640 785 730 830 900Q836 940 800 940H200Q164 940 170 900C215 730 240 640 248 535C265 345 390 215 500 165Z" fill="#111114"/>
<path d="M500 315C585 360 652 450 652 560C652 675 585 765 500 805C415 765 348 675 348 560C348 450 415 360 500 315Z" fill="#F3EEE3"/></g><g id="nose">
<path d="M500 640L522 684L478 684Z" fill="#111114"/></g><g id="teeth">
<path d="M455 722V757M485 727V775M515 727V775M545 722V757" stroke="#111114" stroke-width="11" stroke-linecap="round"/></g><g id="frown">
<path d="M452 754Q500 708 548 754" fill="none" stroke="#111114" stroke-width="14" stroke-linecap="round"/>
<path d="M480 722V744M520 722V744" stroke="#111114" stroke-width="9" stroke-linecap="round"/></g><g id="smile">
<path d="M444 716Q500 772 556 716" fill="none" stroke="#111114" stroke-width="14" stroke-linecap="round"/>
<path d="M480 728V752M520 728V752" stroke="#111114" stroke-width="9" stroke-linecap="round"/></g><g id="ang">
<path d="M392 535L478 580C474 628 440 645 415 625C393 607 386 570 392 535Z" fill="#111114"/>
<path d="M608 535L522 580C526 628 560 645 585 625C607 607 614 570 608 535Z" fill="#111114"/></g><g id="shut">
<path d="M392 575Q435 622 478 575M522 575Q565 622 608 575" fill="none" stroke="#111114" stroke-width="17" stroke-linecap="round"/></g><g id="happy">
<path d="M392 608Q435 540 478 608M522 608Q565 540 608 608" fill="none" stroke="#111114" stroke-width="19" stroke-linecap="round"/></g><g id="doubt">
<ellipse cx="435" cy="590" rx="42" ry="28" fill="#111114"/><ellipse cx="565" cy="572" rx="44" ry="54" fill="#111114"/>
<path d="M388 545L480 556" stroke="#111114" stroke-width="16" stroke-linecap="round"/>
<path d="M524 498Q568 462 610 492" fill="none" stroke="#111114" stroke-width="16" stroke-linecap="round"/></g>
<path id="0" d="M71 2C112 2 135 -26 135 -73C135 -120 112 -147 71 -147C31 -147 7 -120 7 -73C7 -26 31 2 71 2ZM71 -30C56 -30 48 -45 48 -73C48 -100 56 -116 71 -116C86 -116 94 -100 94 -73C94 -45 86 -30 71 -30Z"/>
<path id="1" d="M81 -146H41L9 -124V-90L41 -112H42V0H81Z"/>
<path id="q" d="M39 -46H72V-49C72 -60 77 -66 88 -72C102 -80 111 -90 111 -107C111 -134 89 -147 58 -147C31 -147 7 -134 7 -103H44C44 -111 50 -117 58 -117C65 -117 71 -112 71 -105C71 -97 64 -92 55 -86C44 -79 39 -72 39 -49ZM55 2C68 2 76 -5 76 -17C76 -29 68 -37 55 -37C43 -37 34 -29 34 -17C34 -5 43 2 55 2Z"/>
<path id="A" d="M4 0H49L57 -28H101L110 0H154L106 -146H52ZM65 -57C70 -75 74 -94 78 -113C83 -94 87 -75 93 -57Z"/>
<path id="B" d="M9 0H78C109 0 129 -17 129 -41C129 -62 114 -75 95 -76V-77C112 -81 123 -93 123 -109C123 -131 106 -146 72 -146H9ZM49 -31V-62H68C80 -62 87 -57 87 -46C87 -37 81 -31 67 -31ZM49 -87V-114H66C75 -114 83 -109 83 -101C83 -92 75 -87 65 -87Z"/>
<path id="C" d="M77 2C120 2 141 -28 143 -53H103C101 -41 92 -32 78 -32C59 -32 47 -46 47 -73C47 -98 58 -113 78 -113C93 -113 101 -105 103 -92H143C139 -128 113 -147 77 -147C38 -147 7 -121 7 -73C7 -24 37 2 77 2Z"/>
<path id="D" d="M65 0C110 0 138 -27 138 -73C138 -118 110 -146 65 -146H9V0ZM49 -34V-112H63C86 -112 98 -103 98 -73C98 -42 86 -34 64 -34Z"/>
<path id="E" d="M9 0H114V-32H49V-58H109V-89H49V-114H114V-146H9Z"/><path id="F" d="M9 0H49V-50H105V-81H49V-114H112V-146H9Z"/>
<path id="G" d="M78 2C116 2 144 -21 144 -61V-81H79V-53H105C105 -40 96 -32 79 -32C58 -32 47 -47 47 -73C47 -98 59 -113 79 -113C91 -113 100 -107 102 -97H142C139 -127 112 -147 78 -147C39 -147 7 -120 7 -72C7 -26 36 2 78 2Z"/>
<path id="H" d="M9 0H49V-58H101V0H141V-146H101V-90H49V-146H9Z"/><path id="I" d="M49 -146H9V0H49Z"/>
<path id="K" d="M9 0H49V-36L67 -57L101 0H147L94 -83L145 -146H98L69 -108C59 -96 53 -87 48 -77L49 -114V-146H9Z"/>
<path id="L" d="M9 0H108V-32H49V-146H9Z"/>
<path id="M" d="M9 0H49V-56C49 -67 48 -91 48 -112C53 -90 59 -68 62 -56L79 0H112L129 -56C133 -68 139 -92 143 -114C143 -93 142 -67 142 -56V0H182V-146H119L107 -100C104 -89 99 -67 96 -48C92 -67 88 -89 85 -100L72 -146H9Z"/>
<path id="N" d="M9 0H50V-53C50 -63 49 -79 48 -95C55 -79 60 -68 69 -53L102 0H145V-146H104V-92C104 -81 105 -64 106 -49C100 -65 94 -76 87 -88L52 -146H9Z"/>
<path id="O" d="M78 2C117 2 148 -24 148 -73C148 -121 117 -147 78 -147C38 -147 7 -121 7 -73C7 -24 38 2 78 2ZM78 -32C58 -32 47 -47 47 -73C47 -99 58 -113 78 -113C97 -113 108 -99 108 -73C108 -47 97 -32 78 -32Z"/>
<path id="P" d="M9 0H49V-43H71C104 -43 126 -63 126 -94C126 -125 104 -146 72 -146H9ZM49 -74V-114H63C77 -114 85 -107 85 -94C85 -82 77 -74 63 -74Z"/>
<path id="R" d="M9 0H49V-48H62L88 0H131L101 -54C117 -62 126 -76 126 -96C126 -127 104 -146 72 -146H9ZM49 -79V-114H63C77 -114 85 -108 85 -96C85 -84 77 -79 63 -79Z"/>
<path id="S" d="M69 2C105 2 128 -14 128 -43C128 -65 114 -81 82 -88L70 -90C56 -93 51 -97 51 -104C51 -110 56 -115 68 -115C81 -115 87 -109 88 -100H126C125 -129 103 -147 68 -147C34 -147 9 -129 9 -101C9 -78 25 -66 51 -60L65 -57C82 -54 87 -50 87 -43C87 -36 81 -31 68 -31C53 -31 44 -38 43 -51H6C6 -15 31 2 69 2Z"/>
<path id="T" d="M5 -114H49V0H88V-114H132V-146H5Z"/>
<path id="U" d="M72 2C109 2 135 -19 135 -52V-146H96V-56C96 -42 86 -32 72 -32C59 -32 49 -42 49 -56V-146H9V-52C9 -19 34 2 72 2Z"/>
<path id="X" d="M4 0H50L67 -25C74 -35 76 -40 79 -46C81 -40 84 -35 90 -25L106 0H153L101 -75L147 -146H102L91 -127C85 -118 82 -110 79 -103C76 -110 73 -118 68 -127L56 -146H10L57 -74Z"/>
<path id="Y" d="M59 0H98V-51L151 -146H104L85 -102C82 -96 80 -91 79 -85C76 -91 74 -96 72 -102L51 -146H4L59 -51Z"/>
<path id="Z" d="M10 0H129V-32H88C78 -32 68 -32 58 -31C64 -39 71 -46 76 -53L129 -124V-146H10V-114H55C63 -114 72 -114 81 -114C75 -107 69 -101 64 -94L10 -22Z"/>
</defs>"""
STICKERS = (  # emoji that finds it, viewBox, drawing
    ("💀", "6 5 514 514", """<g transform="rotate(-9 256 330)"><g transform="rotate(-8 256 300) translate(36 -56) scale(.44)"><use href="#robe"/>
<path d="M400 545L470 615M470 545L400 615M530 545L600 615M600 545L530 615" stroke="#111114" stroke-width="21" stroke-linecap="round"/>
<use href="#nose"/><use href="#frown"/></g></g><path d="M44 322Q150 268 250 322T464 292L482 372Q366 412 262 394T58 412Z" fill="#E5322D"/>
<path d="M66 344Q158 294 250 342T456 314M76 390Q166 352 258 374T466 356" fill="none" stroke="#F3EEE3" stroke-width="6"/>
<path d="M112 348l20 -14 20 14 -20 14ZM232 358l20 -14 20 14 -20 14ZM356 350l20 -14 20 14 -20 14Z" fill="#F3EEE3"/>
<path d="M44 328L24 336M47 350L27 360M52 374L32 384M56 398L38 410M466 298L488 290M470 320L492 314M476 342L498 338M480 364L502 362" stroke="#E5322D" stroke-width="8" stroke-linecap="round"/>
<g transform="rotate(-3 256 436)"><rect x="60" y="387" width="392" height="98" rx="16" fill="#111114"/>
<g transform="translate(0 465) scale(0.400)" fill="#F3EEE3"><use href="#R" x="217"/><use href="#U" x="350"/><use href="#G" x="495"/>
<use href="#G" x="645"/><use href="#E" x="796"/><use href="#D" x="919"/></g></g>"""),
    ("🔎", "6 -10 500 500", """<g transform="rotate(0 256 300) translate(36 -56) scale(.44)"><use href="#robe"/><use href="#ang"/><use href="#nose"/><use href="#teeth"/></g><g>
<path d="M352 262L402 322" stroke="#E5322D" stroke-width="24" stroke-linecap="round"/>
<circle cx="304" cy="206" r="66" fill="#F3EEE3" stroke="#E5322D" stroke-width="17"/>
<path d="M272 176L344 212C342 252 314 262 294 246C276 232 268 204 272 176Z" fill="#111114" transform="matrix(-1 0 0 1 612 0)"/>
<path d="M262 190Q270 166 292 158" fill="none" stroke="#fff" stroke-width="9" stroke-linecap="round"/></g>
<g transform="translate(404 322) rotate(-20) scale(1 1)">
<path d="M-26 14L26 14L38 78Q0 92 -38 78Z" fill="#111114" stroke="#3A3A44" stroke-width="4" stroke-linejoin="round"/>
<rect x="-25" y="-22" width="50" height="42" rx="15" fill="#F3EEE3" stroke="#111114" stroke-width="5"/>
<path d="M-9 -20V-3M8 -20V-3" stroke="#111114" stroke-width="5" stroke-linecap="round"/></g><g transform="rotate(-3 256 416)">
<rect x="21" y="379" width="470" height="73" rx="16" fill="#E5322D"/><g transform="translate(0 438) scale(0.300)" fill="#F3EEE3">
<use href="#S" x="120"/><use href="#C" x="253"/><use href="#A" x="403"/><use href="#N" x="562"/><use href="#I" x="764"/><use href="#T" x="822"/>
<use href="#F" x="1007"/><use href="#I" x="1124"/><use href="#R" x="1182"/><use href="#S" x="1316"/><use href="#T" x="1449"/></g></g>"""),
    ("😎", "6 -10 500 500", """<g transform="rotate(4 256 300) translate(36 -56) scale(.44)"><use href="#robe"/>
<path d="M352 530H648V556H640C636 620 606 640 572 640C538 640 520 612 514 566H486C480 612 462 640 428 640C394 640 364 620 360 556H352Z" fill="#111114"/>
<path d="M392 560L424 612M420 560L440 592M552 560L584 612" stroke="#F3EEE3" stroke-width="9" stroke-linecap="round"/><use href="#nose"/>
<use href="#smile"/></g><g stroke="#111114" stroke-width="6" stroke-linejoin="round">
<path d="M388 300L352 372H462L446 318Z" fill="#111114" stroke="#3A3A44" stroke-width="4"/>
<path d="M372 262C388 250 396 232 396 206C396 186 424 186 426 208C427 224 424 236 420 246H462Q476 246 476 260T464 274Q476 276 474 289T460 301Q470 304 467 316T452 327H392Q372 327 372 308Z" fill="#F3EEE3"/>
<path d="M464 274H436M460 301H434" fill="none" stroke-linecap="round"/></g><g transform="rotate(3 256 416)">
<rect x="21" y="379" width="470" height="73" rx="16" fill="#E5322D"/><g transform="translate(0 437) scale(0.290)" fill="#F3EEE3">
<use href="#T" x="124"/><use href="#R" x="261"/><use href="#U" x="395"/><use href="#S" x="539"/><use href="#T" x="673"/><use href="#M" x="858"/>
<use href="#E" x="1049"/><use href="#B" x="1220"/><use href="#R" x="1353"/><use href="#O" x="1487"/></g></g>"""),
    ("😢", "6 -9 500 500", """<g transform="rotate(-5 256 300) translate(36 -56) scale(.44)"><use href="#robe"/>
<path d="M478 528L390 572C392 622 424 648 450 632C474 616 482 572 478 528Z" fill="#111114"/>
<path d="M522 528L610 572C608 622 576 648 550 632C526 616 518 572 522 528Z" fill="#111114"/><use href="#nose"/><use href="#frown"/></g>
<path d="M204 230Q186 260 204 274Q222 260 204 230Z" fill="#4AA8E8" stroke="#111114" stroke-width="4"/><g transform="rotate(-2 256 416)">
<rect x="21" y="376" width="470" height="81" rx="16" fill="#111114"/><g transform="translate(0 440) scale(0.330)" fill="#F3EEE3">
<use href="#S" x="119"/><use href="#O" x="252"/><use href="#R" x="407"/><use href="#R" x="541"/><use href="#Y" x="674"/><use href="#B" x="877"/>
<use href="#O" x="1011"/><use href="#S" x="1166"/><use href="#S" x="1299"/></g></g>"""),
    ("😂", "6 6 483 483", """<g transform="rotate(9 256 300) translate(36 -56) scale(.44)"><use href="#robe"/>
<path d="M396 545L470 582L396 618M604 545L530 582L604 618" fill="none" stroke="#111114" stroke-width="19" stroke-linecap="round" stroke-linejoin="round"/>
<path d="M436 700H564C560 752 530 778 500 778C470 778 440 752 436 700Z" fill="#111114"/>
<path d="M462 700V724M487 700V730M513 700V730M538 700V724" stroke="#F3EEE3" stroke-width="14"/></g>
<path d="M398 120L436 96M412 158L456 152M402 196L440 214M92 150L54 130M82 190L38 192M92 226L56 248" stroke="#E5322D" stroke-width="13" stroke-linecap="round"/>
<g transform="rotate(3 256 416)"><rect x="60" y="367" width="392" height="98" rx="16" fill="#E5322D"/>
<g transform="translate(0 444) scale(0.391)" fill="#F3EEE3"><use href="#H" x="192"/><use href="#A" x="342"/><use href="#H" x="501"/>
<use href="#A" x="651"/><use href="#H" x="810"/><use href="#A" x="960"/></g></g>"""),
    ("☕", "44 2 488 488", """<g transform="rotate(0 256 300) translate(36 -56) scale(.44)"><use href="#robe"/><use href="#happy"/><use href="#nose"/><use href="#smile"/></g>
<path d="M424 274q34 -4 34 26t-38 30" fill="none" stroke="#E5322D" stroke-width="14"/>
<path d="M340 258H430L422 346Q420 358 408 358H362Q350 358 348 346Z" fill="#E5322D"/>
<rect x="334" y="248" width="102" height="18" rx="9" fill="#F3EEE3" stroke="#E5322D" stroke-width="5"/>
<path d="M402 232q-14 -18 0 -34t0 -34M432 232q-14 -18 0 -34t0 -34" fill="none" stroke="#3A3A44" stroke-width="9" stroke-linecap="round"/>
<g transform="translate(350 318) rotate(0) scale(1 1)">
<path d="M-26 14L26 14L38 78Q0 92 -38 78Z" fill="#111114" stroke="#3A3A44" stroke-width="4" stroke-linejoin="round"/>
<rect x="-25" y="-22" width="50" height="42" rx="15" fill="#F3EEE3" stroke="#111114" stroke-width="5"/>
<path d="M-9 -20V-3M8 -20V-3" stroke="#111114" stroke-width="5" stroke-linecap="round"/></g><g transform="rotate(-3 256 416)">
<rect x="164" y="360" width="185" height="112" rx="16" fill="#E5322D"/><g transform="translate(0 449) scale(0.460)" fill="#F3EEE3">
<use href="#G" x="385"/><use href="#M" x="536"/></g></g>"""),
    ("😴", "18 0 490 490", """<g transform="rotate(-10 256 300) translate(36 -56) scale(.44)"><use href="#robe"/><use href="#shut"/><use href="#nose"/>
<ellipse cx="500" cy="738" rx="17" ry="21" fill="#111114"/></g><path d="M96 52A52 52 0 1 0 150 122A42 42 0 1 1 96 52Z" fill="#F2B63C"/>
<g font-family="Inter Black" fill="#E5322D"><g transform="translate(0 180) scale(0.230)" fill="#E5322D"><use href="#Z" x="1570"/></g>
<g transform="translate(0 130) scale(0.310)" fill="#E5322D"><use href="#Z" x="1280"/></g><g transform="translate(0 70) scale(0.380)" fill="#E5322D">
<use href="#Z" x="1125"/></g></g><g transform="rotate(3 256 416)"><rect x="164" y="360" width="185" height="112" rx="16" fill="#111114"/>
<g transform="translate(0 449) scale(0.460)" fill="#F3EEE3"><use href="#G" x="404"/><use href="#N" x="555"/></g></g>"""),
    ("🙅", "12 2 488 488", """<g transform="rotate(0 256 300) translate(36 -56) scale(.44)"><use href="#robe"/><use href="#ang"/><use href="#nose"/><use href="#teeth"/></g>
<g stroke="#3A3A44" stroke-width="4"><path d="M118 330L318 232L342 276L142 376Z" fill="#111114"/></g><g stroke="#3A3A44" stroke-width="4">
<path d="M394 330L194 232L170 276L370 376Z" fill="#111114"/></g><g stroke="#111114" stroke-width="5">
<rect x="322" y="214" width="50" height="46" rx="15" fill="#F3EEE3" transform="rotate(-26 347 237)"/>
<rect x="140" y="214" width="50" height="46" rx="15" fill="#F3EEE3" transform="rotate(26 165 237)"/></g><g transform="rotate(-3 256 416)">
<rect x="105" y="362" width="302" height="107" rx="16" fill="#E5322D"/><g transform="translate(0 448) scale(0.440)" fill="#F3EEE3">
<use href="#N" x="300"/><use href="#O" x="454"/><use href="#P" x="609"/><use href="#E" x="741"/></g></g>"""),
    ("🚩", "5 -10 511 511", """<g transform="rotate(-3 256 300) translate(36 -56) scale(.44)"><use href="#robe"/><use href="#doubt"/><use href="#nose"/><use href="#teeth"/></g>
<path d="M404 62V372" stroke="#3A3A44" stroke-width="13" stroke-linecap="round"/>
<path d="M408 62Q440 42 472 62T502 62V150Q480 168 456 150T408 152Z" fill="#E5322D"/><g transform="translate(404 290) rotate(4) scale(1 1)">
<path d="M-26 14L26 14L38 78Q0 92 -38 78Z" fill="#111114" stroke="#3A3A44" stroke-width="4" stroke-linejoin="round"/>
<rect x="-25" y="-22" width="50" height="42" rx="15" fill="#F3EEE3" stroke="#111114" stroke-width="5"/>
<path d="M-9 -20V-3M8 -20V-3" stroke="#111114" stroke-width="5" stroke-linecap="round"/></g><g transform="rotate(-3 256 416)">
<rect x="21" y="371" width="470" height="90" rx="16" fill="#E5322D"/><g transform="translate(0 443) scale(0.370)" fill="#F3EEE3">
<use href="#R" x="198"/><use href="#E" x="331"/><use href="#D" x="454"/><use href="#F" x="646"/><use href="#L" x="763"/><use href="#A" x="876"/>
<use href="#G" x="1035"/></g></g>"""),
    ("🤨", "6 -6 500 500", """<g transform="rotate(6 256 300) translate(36 -56) scale(.44)"><use href="#robe"/><use href="#doubt"/><use href="#nose"/>
<path d="M462 742L540 726" stroke="#111114" stroke-width="14" stroke-linecap="round"/></g>
<path d="M384 210L412 176L434 194L478 128" fill="none" stroke="#2EA36A" stroke-width="15" stroke-linecap="round" stroke-linejoin="round"/>
<path d="M446 122L484 118L482 158" fill="none" stroke="#2EA36A" stroke-width="15" stroke-linecap="round" stroke-linejoin="round"/>
<g transform="rotate(3 256 416)"><rect x="21" y="376" width="470" height="81" rx="16" fill="#111114"/>
<g transform="translate(0 440) scale(0.330)" fill="#F3EEE3"><use href="#1" x="159"/><use href="#0" x="249"/><use href="#0" x="391"/>
<use href="#X" x="534"/><use href="#q" x="691"/><use href="#S" x="859"/><use href="#U" x="992"/><use href="#R" x="1137"/><use href="#E" x="1270"/></g>
</g>"""),
    ("🪦", "32 3 488 488", """<g transform="rotate(-4 256 300) translate(36 -56) scale(.44)"><use href="#robe"/><use href="#shut"/><use href="#nose"/><use href="#frown"/></g>
<path d="M308 372V266Q308 204 372 204T436 266V372Z" fill="#B9B4A8" stroke="#111114" stroke-width="7"/>
<path d="M372 232V300M350 254H394" stroke="#111114" stroke-width="10" stroke-linecap="round"/>
<g transform="translate(0 344) scale(0.130)" fill="#111114"><use href="#M" x="2443"/><use href="#Y" x="2634"/><use href="#B" x="2837"/>
<use href="#A" x="2971"/><use href="#G" x="3130"/></g><g transform="rotate(-3 256 416)">
<rect x="134" y="361" width="245" height="110" rx="16" fill="#E5322D"/><g transform="translate(0 449) scale(0.450)" fill="#F3EEE3">
<use href="#R" x="407"/><use href="#I" x="541"/><use href="#P" x="599"/></g></g>"""),
    ("❤️", "6 -7 500 500", """<g transform="rotate(0 256 300) translate(36 -56) scale(.44)"><use href="#robe"/><use href="#happy"/><use href="#nose"/><use href="#smile"/></g>
<path d="M256 364C176 316 184 262 220 262C240 262 252 276 256 288C260 276 272 262 292 262C328 262 336 316 256 364Z" fill="#E5322D" stroke="#111114" stroke-width="6" transform="translate(0 2)"/>
<g transform="translate(178 322) rotate(14) scale(1 1)">
<path d="M-26 14L26 14L38 78Q0 92 -38 78Z" fill="#111114" stroke="#3A3A44" stroke-width="4" stroke-linejoin="round"/>
<rect x="-25" y="-22" width="50" height="42" rx="15" fill="#F3EEE3" stroke="#111114" stroke-width="5"/>
<path d="M-9 -20V-3M8 -20V-3" stroke="#111114" stroke-width="5" stroke-linecap="round"/></g><g transform="translate(334 322) rotate(-14) scale(1 1)">
<path d="M-26 14L26 14L38 78Q0 92 -38 78Z" fill="#111114" stroke="#3A3A44" stroke-width="4" stroke-linejoin="round"/>
<rect x="-25" y="-22" width="50" height="42" rx="15" fill="#F3EEE3" stroke="#111114" stroke-width="5"/>
<path d="M-9 -20V-3M8 -20V-3" stroke="#111114" stroke-width="5" stroke-linecap="round"/></g><g transform="rotate(-3 256 416)">
<rect x="21" y="373" width="470" height="85" rx="16" fill="#E5322D"/><g transform="translate(0 441) scale(0.350)" fill="#F3EEE3">
<use href="#T" x="104"/><use href="#H" x="241"/><use href="#A" x="391"/><use href="#N" x="550"/><use href="#K" x="704"/><use href="#Y" x="904"/>
<use href="#O" x="1059"/><use href="#U" x="1214"/></g></g>"""),
)
OUTLINE = ('<filter id="o" x="-10%" y="-10%" width="120%" height="120%"><feMorphology in="SourceAlpha" operator="dilate" radius="5"/>'
           '<feGaussianBlur stdDeviation="3"/><feComponentTransfer result="a"><feFuncA type="linear" slope="9" intercept="-.5"/></feComponentTransfer>'
           '<feFlood flood-color="#fff"/><feComposite in2="a" operator="in" result="w"/>'
           '<feMerge><feMergeNode in="w"/><feMergeNode in="SourceGraphic"/></feMerge></filter>')


def draw() -> list[InputSticker]:
    import resvg_py  # only needed the one time the pack is made
    made = []
    for i, (emoji, box, art) in enumerate(STICKERS, 1):
        svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box}" width="512" height="512">{OUTLINE}{PARTS}<g filter="url(#o)">{art}</g></svg>'
        png = bytes(resvg_py.svg_to_bytes(svg_string=svg, skip_system_fonts=True))
        made.append(InputSticker(sticker=BufferedInputFile(png, f"{i}.png"), format="static", emoji_list=[emoji]))
    return made


async def ready(bot: Bot, owner: int) -> bool:
    """Find the pack, or make it in the owner's name if it does not exist yet."""
    global link
    async with lock:
        if pack:
            return True
        name = f"reaper_by_{(await bot.me()).username}"
        try:
            try:
                found = await bot.get_sticker_set(name)
            except TelegramBadRequest as e:
                if "STICKERSET_INVALID" not in str(e):
                    raise
                await bot.create_new_sticker_set(user_id=owner, name=name, title="Reaper by @" + (await bot.me()).username,
                                                 stickers=await asyncio.to_thread(draw))
                found = await bot.get_sticker_set(name)
        except Exception:  # the scanner must keep working without stickers
            log.exception("the sticker pack is not ready")
            return False
        pack[:] = [s.file_id for s in found.stickers]
        link = f"https://t.me/addstickers/{name}"
        log.info("sticker pack ready: %s", link)
        return bool(pack)


async def sorry(m: Message):
    if len(pack) > SORRY:
        try:
            await m.answer_sticker(pack[SORRY])
        except TelegramAPIError:  # some groups do not allow stickers
            pass


def setup(owner: int):
    @router.message(Command("stickers"))
    async def stickers(m: Message):
        if not await ready(m.bot, owner):
            await m.reply("The stickers are not ready yet. Try again later.")
            return
        try:
            await m.answer_sticker(pack[0])
        except TelegramAPIError:
            pass
        await m.answer("The Reaper sticker pack. It is free.", reply_markup=Kb(inline_keyboard=[[Btn(text="Add the stickers", url=link)]]))
    return router

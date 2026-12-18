#!/bin/sh
# Emergency terminal, usable with BusyBox ash. No shell evaluation of filenames.
set -u
root=${1:?Usage: rescue.sh ROOT}
program=${UNIFA_BIN:-unifa}
ask() { printf '%s > ' "$1"; IFS= read -r answer || exit 0; }
while :; do
 printf '\nUniFA   1 Список   2 Свойства   3 Поиск   4 Копия   5 Переместить\n6 Новая папка   7 В корзину   8 Корзина   9 Восстановить\nu Отменить   r Повторить   a Архив   x Извлечь   i Индекс\nz Распаковать всё   c Проверить архив   h SHA-256   d Дубликаты\nf Избранное   t Создать файл   s Объём   q Выход\n'
 ask 'Команда'
 case "$answer" in
 q) exit 0;;
 d) "$program" "$root" duplicates;continue;;
 f) "$program" "$root" marks;continue;;
 z) op=unpack;;c) op=check;;h) op=hash;;t) op=touch;;s) op=space;;
 u) "$program" "$root" undo;continue;;
 r) "$program" "$root" redo;continue;;
 8) "$program" "$root" bin;continue;;
 i) "$program" "$root" index;continue;;
 3) ask 'Поиск'; "$program" "$root" find "$answer";continue;;
 9) ask 'ID корзины'; "$program" "$root" restore "$answer";continue;;
 1) op=list;;2) op=inspect;;4) op=copy;;5) op=move;;6) op=mkdir;;7) op=trash;;a) op=archive;;x) op=extract;;
 *) continue;;
 esac
 ask 'Путь от корня (. для корня)'
 src=${answer:-.}
 case "$op" in
 copy|move|unpack) ask 'Новый путь'; "$program" "$root" "$op" "$src" "$answer";;
 extract) ask 'Имя в архиве'; member=$answer; ask 'Новый путь'; "$program" "$root" extract "$src" "$member" "$answer";;
 trash) ask 'В корзину? [y/N]'; if [ "$answer" = y ];then "$program" "$root" trash "$src";fi;;
 *) "$program" "$root" "$op" "$src";;
 esac
done

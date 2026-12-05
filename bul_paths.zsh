decode_yol_escaped_v1() {
  REPLY=""
  local input="$1"
  local decoded=""
  local character=""
  local hex=""
  local backslash=$'\\'
  local -i byte_value=0

  while [[ -n "$input" ]]; do
    character="${input[1]}"
    input="${input[2,-1]}"
    if [[ "$character" == [[:cntrl:]] ]]; then
      print -u2 -- "YOL_ESCAPED_V1: kontrol karakteri kaçışlanmamış."
      return 2
    fi
    if [[ "$character" != "$backslash" ]]; then
      decoded+="$character"
      continue
    fi

    if [[ -z "$input" ]]; then
      print -u2 -- "YOL_ESCAPED_V1: eksik kaçış dizisi."
      return 2
    fi
    character="${input[1]}"
    input="${input[2,-1]}"
    case "$character" in
      "$backslash")
        decoded+="$backslash"
        ;;
      t)
        decoded+=$'\t'
        ;;
      n)
        decoded+=$'\n'
        ;;
      r)
        decoded+=$'\r'
        ;;
      x)
        if [[ ${#input} -lt 2 ]]; then
          print -u2 -- "YOL_ESCAPED_V1: eksik onaltılık kaçış."
          return 2
        fi
        hex="${input[1,2]}"
        if [[ "$hex" != [0-9a-fA-F][0-9a-fA-F] ]]; then
          print -u2 -- "YOL_ESCAPED_V1: geçersiz onaltılık kaçış."
          return 2
        fi
        input="${input[3,-1]}"
        hex="${hex:l}"
        byte_value=$(( 16#$hex ))
        if (( byte_value == 0 || (byte_value > 31 && byte_value != 127) )); then
          print -u2 -- "YOL_ESCAPED_V1: izin verilmeyen bayt kaçışı."
          return 2
        fi
        printf -v character '%b' "\\x$hex"
        decoded+="$character"
        ;;
      *)
        print -u2 -- "YOL_ESCAPED_V1: bilinmeyen kaçış dizisi."
        return 2
        ;;
    esac
  done

  REPLY="$decoded"
}

tam_yol() {
  REPLY=""
  local kaynak="$1"
  local yol="$2"
  local path_format="${3-}"
  local decoded=""
  local kok_yolu=""
  local relative=""
  # Kök dizinler ortam değişkenleriyle değiştirilebilir (bkz. bul, saglik).
  local mac_root="${EXOCORTEX_HOME:-$HOME}"
  local apps_root="${EXOCORTEX_APPS:-/Applications}"
  local icloud_root="${ICL:-$HOME/Library/Mobile Documents/com~apple~CloudDocs}"

  if [[ -z "$path_format" ]]; then
    print -u2 -- "İndeks yolu biçimi belirtilmeli."
    return 2
  fi

  case "$path_format" in
    YOL)
      decoded="$yol"
      ;;
    YOL_ESCAPED_V1)
      if ! decode_yol_escaped_v1 "$yol"; then
        REPLY=""
        return 2
      fi
      decoded="$REPLY"
      REPLY=""
      ;;
    *)
      print -u2 -- "Bilinmeyen indeks yolu biçimi: $path_format"
      return 2
      ;;
  esac

  kok_yolu="/${decoded#./}/"
  relative="${decoded#./}"
  if [[ "$decoded" != ./* || -z "$relative" || "$kok_yolu" == *"/../"* ]]; then
    print -u2 -- "İndeks yolu güvenli bir göreli yol değil."
    return 2
  fi

  case "$kaynak" in
    MAC)
      REPLY="$mac_root/$relative"
      ;;
    ICLOUD)
      REPLY="$icloud_root/$relative"
      ;;
    APPS)
      REPLY="$apps_root/$relative"
      ;;
    *)
      print -u2 -- "Bilinmeyen indeks kaynağı: $kaynak"
      return 2
      ;;
  esac
  print -r -- "$REPLY"
}

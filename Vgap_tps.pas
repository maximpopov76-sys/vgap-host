unit VGAP_TPS;
{$A-}
interface
uses VGAP_CNS;
type
     T_CONTROL_DAT = record
       ShipsCRC   : Array[1..500]of Longint ;
       PlanetsCRC : Array[1..500]of Longint ;
       BasesCRC   : Array[1..500]of Longint ;
       Zero       : word ;
     end ;
     T_GRAY_HST   = record
       Experience : array[1..500] of word;
       Storms     : array[1..50] of T_STORM_DATA;
       PBP        : array[1..11] of word ;
       Alliance   : array[1..11] of word;   
     end ;

     CRC_DATA =  record
       S_CRC      : longint;
       P_CRC      : longint;
       B_CRC      : Longint;
       Idonow     : longint;
     end;
     CRC_DATA0 =  record
       S_CRC      : longint;
       P_CRC      : longint;
       B_CRC      : Longint;
     end;

     T_PEACE_OF_GEN = array[1..10] of byte ;
     P_GEN_DAT_DATA = ^T_GEN_DAT_DATA;
     T_GEN_DAT_DATA = record
       Timestamp  : array[1..18] of char;
       p          : Array[1..11] Of Record
                        pl,cs,fs, sb : smallint;
                    End;
       Race       : smallint ;
       PeaceOfGen1: T_PEACE_OF_GEN ;
       PeaceOfGen2: T_PEACE_OF_GEN ; { $80}
       Pwd_Fl     : byte ;
       CRCS       : CRC_DATA0 ;
       isnewpwd   : smallint;      (* if equ 0dh                 *)
       newpwd     : Array[1..10] Of Char; (* *p++ += 0x32;              *)
       TurnNumber : smallint ;
       dts_sum    : smallint;
     end ;
     P_GEN_HST_DATA = ^T_GEN_HST_DATA;
     T_GEN_HST_DATA = record
       ZEROS0     : array [1..$2E] of byte;
       racePresent: array [1..11] of word ;
  //     Zeros2     : array[1..16] of byte;
       SelfGen1   : array[1..11]of T_PEACE_OF_GEN ;
       SelfGen2   : array[1..11]of T_PEACE_OF_GEN ;
       Zeros3     : array[1..$1c2-$120]of byte;
     end ;


type T_FIZZ_BIN_DATA = record
       CRCS       : array [1.. 11] of CRC_DATA0;
       IDonow     : word ;
       string1    : array[1..25] of longint ;
       string2    : array[1..25] of longint ;
       CRC        : longint ;
     end ;

type ENGSPEC_DAT = Array[1..9] of TENGSPEC;
type TORPSPEC_DAT =  Array[1..10] of TTORPSPEC;
type BEAMSPEC_DAT =Array[1..10] of TBEAMSPEC;

function summ(var T ; Count : word ):longint;
function summW(var T ; Count : word ):longint;

implementation

function summ(var T ; Count : word ):longint;
var TT : Array[1..$800] of byte absolute T ;
    i  : integer ;
    W  : longint;
begin
   W := 0 ;
   for i := 1 to Count do
     W:= W+longint(TT[i]);
   summ := W;
end ;

function summW(var T ; Count : word ):longint;
var TT : Array[1..$800] of byte absolute T ;
    i  : integer ;
    W  : longint;
begin
   W := 0 ;
   for i := 1 to Count  do
     W:= W+longint(TT[i]);
   summW := W;
end ;

end .
(*****************************************************************
 *
 * механизм сканировани€ сообщений
 *
 *****************************************************************)

(*
   в программе вводитс€ массив
        ('CR_RATE',@options.ground_kill_factor),...

   в текстовом файле описываютс€ шаблоны писем
      'X Colonize recycle rate : %CR_RATE:percent.1%'
     X - N(число)- на такой строчке смотрим

     формат: %ѕ≈–≈ћ≈ЌЌјя[:формат(number)][.индекс(1)]%
       форматы бывают - percent, number (def), byname, array
       array означает перечисление через зап€тую
   работает это все так:
     - перед сканирование читаем все это добро
     - каждое сообщение сравниваетс€ с шаблонами по пор€дку
       до первого правильного шаблона

     - в сообщении строки должны быть в том пор€дке, как в шаблоне,
       можно

 *)
unit MessScan;
{Template - scanning mechanism}
interface
uses VGAP_Cns,SysUtils,Useful ;

const ifPercent = 1 ;
      ifInteger = 2 ;
      ifBoolean = 3 ;
      ifPBP     = 4 ;

      ofWord    = 100 ;
      ofLong    = 101 ;

    {}
    type TCharArray = Array [0..10000] of char ;
         PCharArray = ^TCharArray ;

    type TTemplateStr = class(TObject)
       FIn,FOut  : integer;
       TS        : PString ;
       Disp      : integer ;
       constructor Create(const _TS:string;_FIn,_FOut:integer);
       function GetObject : Pointer ; virtual ;
       function Apply(Text : PCharArray;var Pen : integer;Len : integer):boolean;virtual;
       function TS_Found(Text : PCharArray;var Pen : integer;Len : integer):boolean;
       procedure RetrieveData(Text : PCharArray;var Pen : integer;Len : integer);
       destructor Destroy ; override ;
    end ;

var BasePointer : Pointer;

    type TRecordTemplate = class(TTemplateStr)
       constructor Create(const _TS:string;var P;_FIn,_FOut:integer);
    end;

    type T11ArrayTemplate = class(TTemplateStr)
       ind : integer ;
       function GetObject : Pointer ; override ;
       constructor Create(const _TS:string;var P;_FIn,_FOut:integer);
       function Apply(Text : PCharArray;var Pen : integer;Len : integer):boolean;override;
    end ;

    type TTemplateStore = class(TTheCollection)
      procedure ApplyTemplate(Text : PCharArray;Len : integer);
    end ;

function GetConfigTemplate : TTemplateStore;
function GetPBPTemplate : TTemplateStore;

implementation

  procedure NewLine(Text:PCharArray;var Pen : integer;Len : integer) ;
  begin
    While (Text^[Pen] <> #$0a)and(Text^[Pen] <> #$0d)and(Pen < Len)
    do inc(Pen)
  end ;

  procedure SkipSpaces(Text:PCharArray;var Pen : integer;Len : integer) ;
  begin
    While ((Text^[Pen] = ' ')or(Text^[Pen] = #$0a)
            or(Text^[Pen] = #$0d))and(Pen < Len)
    do inc(Pen)
  end ;

{-----------------------------------------------------------------------}
{
Text : string;
Pen  : integer ;
}
{
}
procedure TTemplateStore.ApplyTemplate(Text : PCharArray;Len : integer);
var I   : integer ;
    Pen : integer ;
begin
   Pen := 0 ;
   if Pen < Len then
   repeat
     SkipSpaces(Text,Pen,Len);
     for I := 0 to Count-1 do
       with(TTemplateStr(Items[i]))do
         if Apply(Text,Pen,Len) then Break ;
     NewLine(Text,Pen,Len);
   until
     Pen >= Len ;
end ;

{-----------------------------------------------------------------------}
const NL = #$0d ;
{var I : integer ;
    C : char ;
    P : integer ;
}

function TTemplateStr.Apply(Text : PCharArray;var Pen : integer;Len : integer):boolean;
begin
   if TS_Found(Text,Pen,Len) then begin
     RetrieveData(Text,Pen,Len);
     Apply := true
   end else Apply := false ;
end ;

procedure TTemplateStr.RetrieveData(Text : PCharArray;var Pen : integer;Len : integer);
var Res,Res0 : integer ;
begin
  SkipSpaces(Text,Pen,Len);
  Res := 0 ;
  Res0:= 0 ;
  Case FIN of
    ifPercent,ifInteger: begin
      while (Text^[Pen]<>#$d)and((Text^[Pen]<'0')or(Text^[Pen]>'9'))and(Pen < Len) do inc(Pen);
      while (Text^[Pen]>='0')and(Text^[Pen]<='9') do begin
        Res := Res*10+ord(Text^[Pen])-ord('0');
        inc(Pen);
      end ;
      end ;
    ifBoolean :
      if Text^[Pen] = 'Y' then Res := 1;
    ifPBP     :
    begin
      while (Text^[Pen] <> #$0d)and(Text^[Pen] <> #0)and(Pen < Len) do begin
        if      Text^[Pen]='!' then inc(Res0, 512)
        else if Text^[Pen]='+' then inc(Res0,1024)
        else if (Text^[Pen]>='0')and(Text^[Pen]<='9')then
          Res := Res*10+ord(Text^[Pen])-ord('0');
        inc(Pen);
      end ;
      inc(Res,Res0);
    end ;
  end ;
  Case FOUT of
    ofWord: smallint(GetObject^):= Res ;
    ofLong: longint(GetObject^):= Res;
  end
end ;

function TTemplateStr.TS_Found(Text : PCharArray;var Pen : integer;Len : integer):boolean;
var P,I : integer ;
begin
  P := Pen ;TS_Found := False ;
  while ((Text^[p] <> TS^[1]) and (Text[p] <> NL)) and (P <Len) do
    inc(P);
  I := 1;
  if P < Len then begin
    while (Text[p+i-1]=Ts^[i])and (P<Len)and (I<Length(Ts^)) do
      inc(i) ;
    if I = Length(TS^) then begin
      TS_Found := true ;
      Pen := i+p ;
    end
  end
end ;

constructor TTemplateStr.Create(const _TS:string;_FIn,_FOut:integer);
begin
  inherited Create ;
  Ts := NewStr(_TS);
  Fin := _FIn; FOut := _FOut ;
end ;
destructor TTemplateStr.Destroy ;
begin
  if TS <> nil then DisposeStr(Ts);
  inherited Destroy ;
end ;
function TTemplateStr.GetObject : Pointer ;
begin
  GetObject := Pointer(Longint(BasePointer)+Disp);
end ;
{Record template}
constructor TRecordTemplate.Create(const _TS:string;var P;_FIn,_FOut:integer);
begin
  inherited Create(_Ts,_Fin,_Fout) ;
  Disp := Longint(@P)-Longint(BasePointer);
end ;

{sample templates}
function GetPBPTemplate : TTemplateStore;
var T : TTemplateStore ;
    P : T_PBP_ALLIANCE;
begin
  T := TTemplateStore .Create;
  BasePointer := @P ;
  with P do begin
    T.Add(T11ArrayTemplate.Create('(For Ship Build Queue)',PBP[1],ifPBP,oflong));
  end;
  Result := T ;
end ;
function GetConfigTemplate : TTemplateStore;
var T : TTemplateStore ;
    C : TConfigType ;
    P : T_PBP_ALLIANCE;
begin
  T := TTemplateStore .Create;
  BasePointer := @C ;
  with C do begin
{111}
  T.Add(TRecordTemplate.Create('Colonize recycle rate :' ,recycle          ,ifPercent,ofWord));
  T.Add(TRecordTemplate.Create('Odds of a meteor'        ,meteor           ,ifPercent,ofWord));
  T.Add(TRecordTemplate.Create('Antiship space mines'    ,MINE             ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Alchemy ships'           ,alchemy          ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Delete Old Messages'     ,DelOld           ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Disable Passwords'       ,Nopassword       ,ifBoolean,ofWord));

  T.Add(T11ArrayTemplate.Create('Ground Attack Kill Ratio'    ,gkill[1]      ,ifinteger,ofWord));
  T.Add(T11ArrayTemplate.Create('Ground Defense Kill Ratio'   ,opkill[1]     ,ifinteger,ofword));
  T.Add(T11ArrayTemplate.Create('Free fighters at starbases'  ,freefighter[1],ifinteger,ofword));
  T.Add(T11ArrayTemplate.Create('Mining rates'                ,minerates[1]  ,ifinteger,ofword));
  T.Add(T11ArrayTemplate.Create('Tax rates'                   ,taxrate[1]    ,ifinteger,ofword));
{222}
  T.Add(TRecordTemplate.Create('Rebel Build fighters in space'    ,rebelbfs      ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Colonial Build fighters in space' ,coloniesbfs   ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Robotic Build fighters in space'  ,robotbfs      ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Odds of cloak failure'            ,cloakshipopps ,ifPercent,ofWord));
  T.Add(TRecordTemplate.Create('Privateer rob cloaked ships'      ,robcloaked    ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Empire Dark Sense range'          ,darkrange    ,IFiNTEGER,ofWord));

  T.Add(TRecordTemplate.Create('Ships are visible at'        ,shipscan      ,ifInteger,ofWord));
  T.Add(TRecordTemplate.Create('Lizard hiss mission'         ,hiss          ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Rebel ground attack'         ,rebelga       ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Fed super refit'             ,fedsr         ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Web mines'                   ,web           ,ifBoolean,ofWord));

  T.Add(TRecordTemplate.Create('Cloak fuel burn per 100kt'   ,cloakburn     ,ifinteger,ofWord));
  T.Add(TRecordTemplate.Create('Range of sensors'            ,sensorrange   ,ifinteger,ofWord));
  T.Add(TRecordTemplate.Create('New Natives'                 ,nativenew     ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Planets attack ships'        ,planetattack  ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Assimilation rate'           ,cyborga       ,ifPercent,ofWord));
  T.Add(TRecordTemplate.Create('web mine decay'      ,webdecay      ,ifPercent,ofWord));
  T.Add(TRecordTemplate.Create('mine decay'          ,minedecay     ,ifPercent,ofWord));
  T.Add(TRecordTemplate.Create('max mine radius'     ,maxmine       ,ifinteger,ofWord));
  T.Add(TRecordTemplate.Create('isotope TUDR'        ,isotope       ,ifinteger,ofWord));
  T.Add(TRecordTemplate.Create('structure decay'     ,decay         ,ifinteger,ofWord));
  T.Add(TRecordTemplate.Create('Eat supplies?'       ,overpop       ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('0 Fuel ships move?'  ,nofuelmove    ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Mine odds per LY'    ,oddsmine      ,ifPercent,ofWord));
  T.Add(TRecordTemplate.Create('Web odds per LY'     ,oddsweb       ,ifPercent,ofWord));
  T.Add(TRecordTemplate.Create('Detect mine range'   ,mineseerange  ,ifinteger,ofWord));
  T.Add(TRecordTemplate.Create('Mines destroy mines' ,antimine      ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Engine-Shield bonus' ,shieldbonus   ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('E-S Bonus rate'      ,sbrate        ,ifPercent,ofWord));
  T.Add(TRecordTemplate.Create('Col Fgtr Mine sweep' ,cfsweeprate   ,ifinteger,ofWord));
  T.Add(TRecordTemplate.Create('Col Fgtr Web  sweep' ,cfsweepweb    ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Mine Sweep Rate'     ,minesweeprate ,ifinteger,ofWord));
  T.Add(TRecordTemplate.Create('Web Sweep Rate'      ,websweeprate  ,ifinteger,ofWord));
  T.Add(TRecordTemplate.Create('Hiss effect per ship',lizardmaxhiss ,ifinteger,ofWord));
  T.Add(TRecordTemplate.Create('Rob fail rate'       ,robfailrate   ,ifinteger,ofWord));
  T.Add(TRecordTemplate.Create('ATT/NUK attack Reb'  ,rebelnoatt    ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('ATT/NUK attack Fas'  ,fascistnoatt  ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Mine Sweep Range'    ,minesweeprange,ifinteger,ofWord));
  T.Add(TRecordTemplate.Create('Web Sweep Range'     ,websweeprange ,ifinteger,ofWord));
  T.Add(TRecordTemplate.Create('Science Missions'    ,sciencemissions,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Cloaked Mine Odds'   ,cloakedmineodds,ifPercent,ofWord));
  T.Add(TRecordTemplate.Create('Cloak Prevent Damage',nocloakdamage ,ifPercent,ofWord));

{
     fedcrewbonus
     oddssm
     smminN
     smminD
     smminT
     smminM
     smmaxN
     smmaxD
     smmaxT
     smmaxM

     numlg
     lgminN
     lgminD
     lgminT
     lgminM
     lgmaxN
     lgmaxD
     lgmaxT
     lgmaxM
     meteormess
}
  T.Add(TRecordTemplate.Create('One engine ships tow'   ,onetow        ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Hyper drive ships'      ,hyper         ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Climate Death Rate'     ,cdeathrate    ,ifPercent,ofWord));
  T.Add(TRecordTemplate.Create('Gravity wells'          ,gwell         ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Crystal desert advant'  ,crysclim      ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Mines destroy webs'     ,nweb          ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Climate limits pop'     ,clpop         ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Max income per planet'  ,maxincome     ,ifinteger,ofWord));
  T.Add(TRecordTemplate.Create('Ion Storms'             ,ionstorm      ,ifinteger,ofWord));
  T.Add(TRecordTemplate.Create('Firecloud Chunnel'      ,chunnel       ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Super-Spy Deluxe'       ,spiboost      ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Ion Storms hide mines'  ,ionminehide   ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Fascist Glory Device'   ,glory         ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Loki anti-cloak'        ,loki          ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Lady Royal Gambling'    ,lady          ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Cloaked ships attack'   ,cloakattack   ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Ship cloning'           ,clone         ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Crys/Priv Boarding'     ,boarding      ,ifBoolean,ofWord));
  T.Add(TRecordTemplate.Create('Imperial Assault'       ,imperialAssult,ifBoolean,ofWord));

  T.Add(TRecordTemplate.Create('Cobol fuel per LY' ,cobolfuel,ifinteger,ofWord));
  T.Add(TRecordTemplate.Create('Aries makes fuel' ,aries,ifboolean,ofWord));
  T.Add(TRecordTemplate.Create('Bioscanners' ,bioscaner,ifboolean,ofWord));
  T.Add(TRecordTemplate.Create('Hull tech mine slow' ,hulltechmine,ifinteger,ofWord));

  end ;
  BasePointer := @P ;
  T.Add(T11ArrayTemplate.Create('(For Ship Build Queue)',P.PBP[1]        ,ifPBP,oflong));

  GetConfigTemplate := T ;
end ;

constructor T11ArrayTemplate.Create(const _TS:string;var P;_FIn,_FOut:integer);
begin
  inherited Create(_TS,_Fin,_FOut);
  Disp := Longint(@P)-Longint(BasePointer);
end ;

function T11ArrayTemplate.GetObject : Pointer ;
begin
  GetObject := Pointer(Longint(BasePointer)+Disp+(Ind-1)*2);
end ;
function T11ArrayTemplate.Apply(Text : PCharArray;var Pen : integer;Len : integer):boolean;
var I : integer ;
begin
  Apply := true ;
  if TS_Found(Text,Pen,Len) then begin
    NewLine (Text,Pen,Len);
    for I := 1 to 11 do begin
      SkipSpaces(Text,Pen,Len);
      inc(Pen,3);
      Ind := I ;
      RetrieveData(Text,Pen,Len) ;
      NewLine (Text,Pen,Len);
    end
  end else
    Apply := false ;
end ;

end.

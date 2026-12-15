unit VGAP_CNS;
{Константы для ВСЕХ}
interface

const MAX_PLANET_NUMBER = 500 ;
      MAX_SHIP_NUMBER   = 500 ;
      MAX_MINES_NUMBER  = 500 ;
      MAX_MAP_X_SIZE    = 4000;
      MAX_MAP_Y_SIZE    = 4000;
      MAX_OBJECT_NUMBER = 100 ;
      MAX_RACE_NUMBER   = 11  ;
      MAX_HULL_NUMBER   = 105 ;
      MAX_STORM_NUMBER  = 50  ;
      MAX_Mine_NUMBER   = 500 ;
      MAX_UFO_NUMBER    = 100 ;

      LONG_RACE_NAME_LENGTH   = 30;
      MIDDLE_RACE_NAME_LENGTH = 20;
      SHORT_RACE_NAME_LENGTH  = 12;

const
      fn_XYPLAN_DAT = 'XYPLAN.DAT';
      fn_XYPLAN_HST = 'XYPLAN.HST';
      fn_BDATA_HST  = 'BDATA.HST';
      fn_BDATA_DAT  = 'BDATA%d.DAT';
      fn_BDATA_DIS  = 'BDATA%d.DIS';
      fn_PDATA_HST  = 'PDATA.HST';
      fn_PDATA_DAT  = 'PDATA%d.DAT';
      fn_PDATA_DIS  = 'PDATA%d.DIS';
      fn_SHIP_HST   = 'ship.hst';
      fn_PSHIP_DAT  = 'ship%d.dat';
      fn_PSHIP_DIS  = 'ship%d.dis';
      fn_TARGET_DAT = 'target%d.dat';
      fn_MINES_HST  = 'mines.hst';
      fn_RACE_NM    = 'race.nm';
      fn_CONFIG_dat = 'hconfig.dat';
      fn_SHIPXY_DAT = 'shipxy%d.dat';
      fn_KORE_DAT   = 'kore%d.dat';
      fn_Mess_DAT   = 'mdata%d.dat';

      fn_HOST_EXE      = 'host.exe';
      fn_VPA_EXE       = 'VPA.EXE';
      fn_GEN_HST       = 'gen.hst';
      fn_GEN_DAT       = 'gen%d.dat';
      fn_NEXTTURN_HST  = 'nextturn.hst';
      fn_LASTTURN_HST  = 'lastturn.hst';
      fn_HCONFIG_HST   = 'hconfig.hst';
      fn_HULLSPEC_DAT  = 'hullspec.dat';
      fn_ENGSPEC_DAT   = 'engspec.dat';
      fn_BEAMSPEC_DAT  = 'beamspec.dat';
      fn_TORPSPEC_DAT  = 'torpspec.dat';
      fn_InternalNames = 'internal.nm';
      fn_Init_tmp      = 'init.tmp';
      fn_Gray_hst      = 'Grey.hst';

      fn_Control_DAT   = 'control.dat';
      fn_Contrl_DAT    = 'contrl%d.dat';

{const PCH:array[0..11] of string[2] =('?','1','2','3','4','5','6','7','8','9','10','11');}

{XYPLAN.DAT structure!
  Array[0..500]of struct(X,Y,Z:smallint);
}
{$A-}
type XY_PLAN_DAT_RECORD = record
  X,Y,Z : smallint ;
end ;

type TPLAN_ADD = record
  Id : smallint ;
  Climat : smallint ;
  ClimatType : smallint;
  species : smallint ;
  SPI     : smallint;
  {Native/colonists}
  eleC,Native : longint;
  eleCNext,NativeNext : longint;
  EleCMax, NativeMax : Longint ;
  happynessC,TaxC,happynessN,TaxN : smallint;
  happynessCNext,happynessNNext : smallint;

  TaxationC : longint ;
  TaxationN : longint ;
  Taxation  : longint ;
end ;
type PSHIPXY = ^TSHIPXY ;
     TSHIPXY = record
    data : array[1..500] of record
             X,Y  : smallint;
             Race : smallint;
             mass : smallint ;
           end ;
    Timestamp : array[1..10] of char;
  end ;
TYPE PPLANTYPE = ^PLANTYPE ;
     PLANTYPE = record
   pNum,Id :  smallint;{'the player race & ID number of this planet}
   fCode   : array[1..3]of char ;  { 'the friendly code}
   mines,factories,SDI : smallint ;
   eleN,eleT,eleD,eleM,eleC,eleS,money :Longint ;
     {   'KT's of Neutronium,Tritanium ,Duranium ,
         Molybdenum, colony clans, supplies, money reserves}
   resN,resT,resD,resM :longint ;  {'eleN,T,D,M contained within planet}
   easyN,easyT,easyD,easyM : smallint ;{(0-100) odds of mining eleN,T,D,M}
   taxC,taxN : smallint ;{             {'tax rate of colonists natives}
   happynessC,happynessN : smallint ;{ {'happyness of colonists,natives}
   SPI :smallint ;                     {'socio political index}
   native :longint;                {'native population"}
   species : smallint ;{               {'type of native population}
   climate : smallint ;{               {'weather conditions}
   bStarbase : smallint ;{             {'build a starbase!}
END;

type PBASETYPE = ^BASETYPE ;
     BASETYPE = record
   ID :smallint;{                    'same as planet ID #}
   pNum :smallint;{                  'race ID number of base}
   defense :smallint;{               'defense power}
   damage :smallint;{}
   techE :smallint;{                 'engine tech level}
   techH :smallint;{                 'hull tech level}
   techW :smallint;{                 'weapon tech level}
   techT :smallint;{                 'torpedoe tech level}
   storeE:array[1..9]of smallint;{        'count of engines in storeage}
   storeH:array[1..20]of smallint;{       'count of hulls in storeage}
   storeW:array[1..10]of smallint;{       'count of weapons in storeage}
   storeT:array[1..10]of smallint;{       'count of tubes in storeage}
   storeTorps:array[1..10]of smallint;{   'count of torps in storeage}
   storeF :smallint;{                'count of fighters in storeage}
   workonshipID :smallint;{          'id of ship to work on}
   workonshipAction :smallint;{      'action flag 1=fix 2=scrap}
   mission :smallint;{               'mission number}
   makeshipH :smallint;{             'make ship with this hull}
   makeshipE :smallint;{             'make ship with this engine}
   makeshipW :smallint;{             'make ship with this weapon}
   makeshipWc :smallint;{            '(this many of em weapons)}
   makeshipT :smallint;{             'make ship with this type launcher}
   makeshipTc :smallint;{            '(this many of em launchers)}
   makeshipFc :smallint;{            'make ship with this many fighters}
END ;

TYPE PMINESTYPE=^MINESTYPE;
     MINESTYPE= record
   X,Y,r :smallint;
   Z : longint;
   W:smallint;
END  ;
TYPE PSHIPSHORT=^SHIPSHORT;
     SHIPSHORT= record
   ID :smallint;{       'ID number of ship}
   pNum :smallint;{     'Player ID number}
   warp :smallint;{     'Warp factor}
   xShip :smallint;{    'X}
   yShip :smallint;{    'Y}
   hull :smallint;{     'Hull type}
   heading :smallint;{  'ships heading}
   nm :array[1..20]of char;{'ship name}
END  ;

TYPE PSHIPTYPE = ^SHIPTYPE;
     SHIPTYPE = record
   ID :smallint;{       'ID number of ship}
   pNum :smallint;{     'Player ID number}
   fCode :array[1..3] of char;{'Friend ID code}
   warp :smallint;{     'Warp factor}
   xWay :smallint;{     'DX to waypoint from X}
   yWay :smallint;{     'DY to waypoint from Y}
   xShip :smallint;{    'X cor.}
   yShip :smallint;{    'Y cor.}
   eng :smallint;{      'engine type}
   hull :smallint;{     'hull type}
   weapon :smallint;{   'weapon type}
   wbanks :smallint;{   'number of weapon banks}
   bays :smallint;{     'number of fighter bays
                       'if bays>0 then tube and tbanks are ignored
                       'a ship may have fighter or torpedoes
                       'NOT both}
   tube :smallint;{     'torpedoe launcher type}
   torp :smallint;{     'number of torpedoes/fighters}
   tbanks :smallint;{   'number of torpedoe banks}
   mission :smallint;{  'ship mission type}
   enemy :smallint;{    'primary enemy ID number}
   tow :smallint;{      'ID # of ship in tow}
   damage :smallint;{   'amount of damage done to ship}
   crew :smallint;{     'number of crew}
   col :smallint;{      'number of colonists X 100}
   nm :array[1..20]of char;{   'name of ship}
   eleN :smallint;{     'Neutronium}
   eleT :smallint;{     'Tritanium}
   eleD :smallint;{     'Duranium}
   eleM :smallint;{     'Molybdenum}
   eleS :smallint;{     'supplies (Carbon Matrix)}
   unN :smallint;{      'unload Neutronium}
   unT :smallint;{      'unload Tritanium}
   unD :smallint;{      'unload Duranium}
   unM :smallint;{      'unload Molybdenum}
   unCol :smallint;{    'unload Colonists}
   unS :smallint;{      'unload Supplies}
   unplanet :smallint;{ 'unload on to planet target number}
   transN :smallint;{   'transport Neutronium}
   transT :smallint;{   'transport Tritanium}
   transD :smallint;{   'transport Duranium}
   transM :smallint;{   'transport Molybdenum}
   transC :smallint;{   'transport Colonists}
   transS :smallint;{   'transport Supplies}
   transtarget :smallint;{ 'transport target ship ID number}
   iTarget :smallint;{  'intercept target ship ID number}
   cash :smallint;{     'the amount of cash on board the ship}
END ;

TYPE HULLSPECTYPE = record
   nm :array [1..30] of char; {  'hull class name}
   bin : smallint ;{      'the bin resource file slot image}
   doa : smallint ;{      'the image of a heavily damaged ship}
   eleT : smallint ;{     'amount of Tritanium needed to build}
   eleD : smallint ;{     'amount of Duranium needed to build}
   eleM : smallint ;{     'amount of Molybdenum needed to build}
   eleN : smallint ;{     'maximun Neutronium that can be carried}
   crew : smallint ;{     'maximum crew}
   engines : smallint ;{  'number of engines required to build}
   mass : smallint ;{     'mass of hull}
   tech : smallint ;{     'tech level of ship}
   cargo : smallint ;{    'maximum cargo (does not include neutronium)}
   bays : smallint ;{     'maximum number of fighter bays}
   torp : smallint ;{     'maximum number of torp tubes}
   weapon : smallint ;{   'maximum number of beam weapons]}
   cost : smallint ;{    'cost to build}
END ;

TYPE TENGSPEC = record
   nm :array[1..20] of char;//'name of engine
   cost : smallint ; //       'cost to build one
   eleT : smallint ; //       'amount needed to build one
   eleD : smallint ; //       'amount needed to build one
   eleM : smallint ; //       'amount needed to build one
   tech : smallint ; //       'tech level needed to build one
   ec:array[1..9] of longint;//    'energy cost to go all warp speeds per 10,000 mt
   //                         'energy cost is in mt's
END ;
TYPE TTORPSPEC  = record
   nm :array[1..20] of char;
   cost : smallint ; //     'cost of one torpedoe
   tubecost : smallint ; // 'cost of the launch tube
   eleT : smallint ; //     'needed to build tube
   eleD : smallint ; //     'needed to build tube
   eleM : smallint ; //     'needed to build tube
   mass : smallint ; //     'mass of the weapon bank
   tech : smallint ; //     'tech level
   kill : smallint ; //     'the life killing power of the weapon
   smash : smallint ; //    'the ablity to smash a ship to bits
                      // 'to build One torpedoe of any type
                      // 'requires 1 eleN + 1 T.D.M
END ;
TYPE TBEAMSPEC = record
   nm : array[1..20] of char;//
   cost : smallint ; //     'cost to build
   eleT : smallint ; //
   eleD : smallint ; //
   eleM : smallint ; //
   mass : smallint ; //     'mass of the weapon bank
   tech : smallint ; //     'tech level
   kill : smallint ; //     'the life killing power of the weapon
   smash : smallint ; //    'the ablity to smash a ship to bits
END;

type TKOREMINE = record
   X,Y : word;
   radius : word ;
   Owner : word ;
end;

{config!!!}
//'Version 3.2
TYPE
  TCONFIGTYPE = record
   recycle          :smallint ; // '% of ore recovered from colonizing ships
   meteor           :smallint ; // '% odds of one large meteor impact
   mine             :smallint ; // 'flag mine fields yes (1) or no (0)
   Alchemy          :smallint ; // 'flag alchemy yes (1) or no (0)
   delold           :smallint ; // 'flag delete old messages yes (1)
   nopassword       :smallint ; // 'flag disable passwords yes (1)
   gkill: array[0..11] of smallint ; //        'ground combat kill ratios
   opkill:array[0..11] of smallint ; //       'ground combat defense factor
   freefighter:array[0..11] of smallint ; //  'number of free fighters
   minerates:array[0..11] of smallint ; //   'mineral mining rates
   taxrate:array[0..11] of smallint ; //      'tax 50% to 500%
   rebelbfs         :smallint ; // 'build fighters in space
   coloniesbfs      :smallint ; // 'build fighters in space
   robotbfs         :smallint ; // 'build fighters in space
   cloakshipopps    :smallint ; // '0% - 50% cloak ship falure
   robcloaked       :smallint ; // 'rob cloaked ships (yes/no)
   shipscan         :smallint ; // 'ship scan range limit
   darkrange        :smallint ; // 'range of dark sence
   hiss             :smallint ; // 'hiss mission on and off
   rebelga          :smallint ; // 'rebel ground attack on and off
   fedsr            :smallint ; // 'super refit on and off
   web              :smallint ; // 'web mines on and off
   cloakburn        :smallint ; // 'cloaked ship fuel burn 1 to 50 kt
   sensorrange      :smallint ; // 'range of the sensor mission
   nativenew        :smallint ; // 'add new natives
   planetattack     :smallint ; // 'planets attack ships (yes/no)
   cyborga          :smallint ; // 'cyborg assimulation rate (1-100)
   webdecay         :smallint ; // 'web mine decay rate
   minedecay        :smallint ; // 'mine field decay rate
   maxmine          :smallint ; // 'max mine field radius in lightyears
   isotope          :smallint ; // 'new mineral form rate
   decay            :smallint ; // 'decay of structures on underpop planet
   overpop          :smallint ; // 'eat supplies? (yes/no)
   nofuelmove       :smallint ; // 'ships without fuel can move (yes/no)
   oddsmine         :smallint ; // 'odds of hitting a mine
   oddsweb          :smallint ; // 'odds of hitting a web mine
   mineseerange     :smallint ; // 'range that you can see mines
   antimine         :smallint ; // 'mines distroy enemy mines
   shieldbonus      :smallint ; // 'engine shield bonus shield
   sbrate           :smallint ; // 'engine shield bonus % rate
   cfsweeprate      :smallint ; // 'colonies fighter sweep rate
   cfsweepweb       :smallint ; // 'colonies fighter sweep web mines (yes/no)
   minesweeprate    :smallint ; // 'rate that weapons sweep mines
   websweeprate     :smallint ; // 'rate that weapons sweep web mines
   lizardmaxhiss    :smallint ; // 'the max that a hiss mission can effect planet
   robfailrate      :smallint ; // 'the odds that the rob mission will fail
   rebelnoatt       :smallint ; // 'planets can attack rebels (yes/no)
   fascistnoatt     :smallint ; // 'planets can attack fascists (yes/no)
   minesweeprange   :smallint ; // 'the range that a mine field can be sweeped
   websweeprange    :smallint ; // 'the range that a web field can be sweeped
   sciencemissions  :smallint ; // 'ship science missions
   cloakedmineodds  :smallint ; // 'the odds that a cloaked ship will hit a mine
   nocloakdamage    :smallint ; // 'the amount of damage that prevents cloaking
   fedcrewbonus     :smallint ; // 'fed ships get a combat bonus (yes/no)

   oddssm           :smallint ; // 'odds of small meteor impacts
   smminN           :longint ; //    'minimum Neutronium in meteor
   smminD           :longint ; //
   smminT           :longint ; //
   smminM           :longint ; //
   smmaxN           :longint ; //    'maximum Neutronium in meteor
   smmaxD           :longint ; //
   smmaxT           :longint ; //
   smmaxM           :longint ; //

   numlg            :smallint ; // 'number of large meteors to impact
   lgminN           :longint ; //    'minimum Neutronium in meteor
   lgminD           :longint ; //
   lgminT           :longint ; //
   lgminM           :longint ; //
   lgmaxN           :longint ; //    'maximum Neutronium in meteor
   lgmaxD           :longint ; //
   lgmaxT           :longint ; //
   lgmaxM           :longint ; //
   meteormess      :smallint ; // 'send meteor messages?

   onetow          :smallint ; // 'a ship with one engine can tow another
   hyper           :smallint ; // 'hyper space jumps
   cdeathrate      :smallint ; // 'colonist death rate
   gwell           :smallint ; // 'grivity wells
   crysclim        :smallint ; // 'crystals immune to bad climates
   nweb            :smallint ; // 'normal mines destroy web mines
   clpop           :smallint ; // 'climate limits population
   maxincome :longint ; //          'max income that the planet can make per turn
   ionstorm        :smallint ; // '0%-100% The activity rating of Ion storms
   chunnel         :smallint ; // 'warp chunnel
   spiboost        :smallint ; // 'super spi bonus
   ionminehide     :smallint ; // 'ion storms hide mines
   glory           :smallint ; // 'klingon glory device (D19, Saber)
   loki            :smallint ; // 'loki anti-cloaking
   lady            :smallint ; // 'laby royal gambing
   cloakattack     :smallint ; // 'cloaked ships can attack
   clone           :smallint ; // 'ships can be cloned
   boarding        :smallint ; // 'crystals and privateers can capture with tow
   imperialAssult  :smallint ; // 'super star destroyer can take planets with 10 c
   cobolfuel       : smallint;
   aries           : smallint ;
   bioscaner       : smallint;
   hulltechmine    : smallint;
   Zero            : smallint;
END ;

  T_PBP_ALLIANCE = record
    PBP      : array[0..11]of smallint;
    Alliances : array[0..11]of smallint;
  end;

type T_STORM_DATA = record
   X,Y : word;
   Radius,Voltage : word ;
   Heading : word ;
   Growing : word ; {0 - weakening  1 - growing}
   IDonnow : longint ;
end ;

implementation
end.

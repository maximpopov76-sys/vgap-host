unit VGAP_Universe;

interface
uses VGAP_CNS,Windows,Graphics,Classes,SYSUtils,
     Useful,Math,VGAP_TPS,reader,
     VGAP_Dta,MessScan ,Links;

type TGameStore = class ;

     TUniverse = class(TTheCollection)
      Turn      : integer ; {0 - current}
      Store     : TGameStore ;
      CurrentPlayer  : word ;// = 2;
      TempDirectory : PString ;

      PLANETS : array [1..MAX_PLANET_NUMBER] of TPlanet     ;
      SHIPS   : array [1..MAX_PLANET_NUMBER] of TShip       ;
      ObjectS : array [1..MAX_OBJECT_NUMBER] of TVGAP_Object;
      StormS  : array [1..MAX_STORM_NUMBER ] of TIonStorm   ;
      AllMine : array [1..MAX_Mine_NUMBER  ] of TMinefield  ;
      UFOS    : array [1..MAX_UFO_NUMBER   ] of TUFO        ;
      PBPS    : T_PBP_ALLIANCE;
      Masses  : array [1..MAX_PLANET_NUMBER] of smallint    ;

      procedure Read ;
      procedure Draw(const Canvas:TCanvas;Zoom:single);
      function  FindNearestObject(_X,_Y:integer;Obj:word;var ObjId:TVgap_Object):single;
      function  NewPlanet(I:integer;P:TPlanet):TPlanet;
      function  NewShip(I:integer;S:TShip):TShip;
      function  NewStorm(I:integer;S:TIonStorm):TIonStorm;
      function  NewMField(I:integer;S:TMinefield):TMinefield;
      function  NewUFO(I:integer;S:TUFO):TUFO;
      function  NewObject(I:integer;O:TVGAP_Object):TVGAP_Object;
      procedure StoreGameFiles ;
      function  FindFile(const S : string):string;
      function  GetShipName(I : integer):string;
      destructor Destroy ; override;
      constructor Create(const TempDir :string;_Store:TGameStore);
      procedure LinkShip(S:TShip) ;
      {--------------------------------------------------------}
      procedure Correct_Control_DAT;
      procedure Correct_FIZZ_BIN(var GENDAT : T_GEN_DAT_DATA);
      procedure Correct_GEN_DAT(var Data : T_GEN_DAT_DATA);

{      procedure StepNext;}
    end ;

    TGameStore = class(TTheCollection)
      Game_directory    : PString;//= 'h:\planets\games\robo.tst\' ;
      Planets_Directory : PString ;//string = 'h:\planets\soft\HOST\';
      RaceName      : array[0..2] of array[0..11] of PString;
      PlanetNames   : array[0..MAX_PLANET_NUMBER]of PString;
      HULLS : array[1..MAX_HULL_NUMBER] of HULLSPECTYPE ;
      ENGS  : ENGSPEC_DAT;
      BEAMS : BEAMSPEC_DAT ;
      TORPS : TORPSPEC_DAT ;

      ClimatTypes : array[0..5] of PString ;
      Nation      : array[0..9] of PString ;
      GovnmType   : array[0..9] of PString ;
      Config : TCONFIGTYPE ;

      constructor Create (const GameDir,PlanDir :string) ;
      function FindFile (const S : string):string;
      function Read_RaceNames:boolean ;
      function Read_PlanetsNames:boolean;
      destructor Destroy ; override;
      function GetHullName(I : integer):string;
      function GetPlanetName(I : integer):string;
    end ;

var Universe : TUniverse ;

implementation
constructor TUniverse.Create(const TempDir :string;_Store:TGameStore);
begin
  inherited Create;
  Store := _Store ;
  if TempDir = '' then
  TempDirectory := NewStr(Store.Game_Directory^);
end ;

function TUniverse.GetShipName(I : Integer):string;
var S : string ;
begin
  if Ships[i] <> nil then With Ships[i] do begin
    SetLength(S,sizeof(Data.nm));
    System.Move(Data.nm,S[1],Length(S));
    GetShipName := Trim(S);
  end else
    GetShipname := '????'
end ;

function TGameStore.GetPlanetName(I : integer):string;
begin
  GetPlanetName := PlanetNames[i]^;
end ;

function TGameStore.GetHullName(I:integer):string;
var S : string ;
    j : integer ;
begin
  SetLength(S,sizeof(HULLS[I].nm));
  System.Move(HULLS[I].nm,s[1],Length(S));
  for J := 2 to Length(S) do
    if (S[J]>='A')and(S[J]<='Z') then inc(byte(S[J]),32);
  GetHullName := Trim(S);
end ;

procedure TUniverse.LinkShip(S : TShip);
var I : integer ;
begin
  for i := 1 to MAX_PLANET_NUMBER do
    if Planets[i].X = S.X then
      if Planets[i].Y = S.Y then begin
        S.Planet := Planets[i];
        S.Next := Planets[i].Ship;
        Planets[i].Ship := S;
        Exit
      end ;
  S.Acselerat := (S.Data.Hull >=44)and(S.Data.Hull <=46)
end ;


procedure TUniverse.Read;
var CTimeStamp : array[1..10] of char;
var KM : TKOREMINE;
  procedure Read_InternalNames;
  var
      F : TFileStream ;
      W : word ;
      R : smallint ;
      S : string ;
  begin
    if FileExists (fn_InternalNames) then
    Try
      F := TFileStream.Create(fn_InternalNames,fmOpenRead);
      While F.Size > F.Position do begin
        W := 0 ; F.Read(W,1);
        SetLength(S,W);
        F.Read(S[1],W);
        F.Read(W,2) ;
        F.Read(R,2) ;

        if Ships[W] <> nil then
          if Ships[w].Data.pNum = R then begin
            if Ships[W].InternalName <> nil then
              DisposeStr(Ships[W].InternalName);
            Ships[W].InternalName := NewStr(S);
          end
      end ;
    finally
      F.Free ;
    end ;
    for W := 1 to MAX_SHIP_NUMBER do begin
      if SHIPS[w] <> nil then
        with SHIPS[w] do
        if Data^.pNum = CurrPl then
          if InternalName = nil then
             InternalName := NewStr(Store.GetHullName(Data^.hull))
    end ;
  end ;
  procedure MessScan;
  var FF : TFileStream ;
      S : String ;
      T : TTemplateStore ;
      reader : TVGAPMessageReader ;
      St : TStringList;
      FB : PCharArray ;
  begin
     S := FindFile(SubstDig(fn_Mess_DAT,CurrPl));
     if S <> '' then begin
       FF:= TFileStream.Create(S,fmOpenRead);
       reader := TVGAPMessageReader.Create(FF);
       St:= TStringList.Create ;
       repeat reader.GetNewMess(St);
         S := St[0];
         SetLength(S,7);
         if (S='(-c0000') or (S='-c0000)') then begin
           T := GetPBPTemplate ;
           BasePointer := @PBPS ;
           FB :=PCharArray(@St.Text[1])  ;
           T.ApplyTemplate(FB,300);
           T.Free ;
           T := nil ;
         end;
       until reader.CurrMess=0;
       St.Free;
       reader.Free;
     end
  end ;
  procedure ReadCommonDATA ;
  var I : word ;
      F : TFileStream ;
      Data  : XY_PLAN_DAT_RECORD;
  begin
{ XYplan dat }
     F:= TFileStream.Create(FindFile(fn_XYPLAN_DAT),fmOpenRead);
     for I := 1 to MAX_PLANET_NUMBER do begin
       F.Read(Data,SizeOf(Data));
       NewPlanet(i,TPlanet.Create(Data.X,Data.Y,I)) ;
     end ;
     F.Free ;
{read timestamp}
     F:= TFileStream.Create(FindFile(SubstDig(fn_GEN_DAT,CurrPl)),fmOpenRead);
     F.Read(CTimeStamp,SizeOf(CTimeStamp));
     F.Free ;
  end;

  procedure Read_DATA(P: integer) ;
  var I,W : word ;
      F : TFileStream ;
      Data1 : PPLANTYPE ;
      Base  : PBASETYPE ;
      SHIP  : PSHIPTYPE ;
      SSHIP : PSHIPSHORT;
      StormData :T_STORM_DATA;
      Acc : integer;
      SHIPXY : PSHIPXY;
      S : string ;
      Mass : word ;
      TS : array[1..10] of char ;
  begin
{ Check TimeStamp}
     S := FindFile(SubstDig(fn_GEN_DAT,P));
     if S <> '' then begin
       F:= TFileStream.Create(S,fmOpenRead);
       F.Read(TS,SizeOf(CTimeStamp));
       F.Free ;
     end else
       exit ;
     if StrLComp(@TS,@CTimeStamp,SizeOf(CTimeStamp))=0 then begin
{ PData?.dat }
       S := FindFile(SubstDig(fn_PDATA_DIS,P));
       if S <> '' then
       begin
         F:= TFileStream.Create(S,fmOpenRead);
         F.read(W,SizeOf(W));
         for I := 1 to W do begin
           New(Data1);
           F.Read(Data1^,SizeOf(Data1^));
           TPlanet(PLANETS[Data1^.Id]).Data:= Data1
         end ;
         F.Free ;
       end;

{ BData?.dat}
       S := FindFile(SubstDig(fn_BDATA_DIS,P));
       if S <> '' then
       begin
         F:= TFileStream.Create(S,fmOpenRead);
         F.read(W,SizeOf(W));
         for I := 1 to W do begin
           New(Base);
           F.Read(Base^,SizeOf(Base^));
           PLANETS[Base^.Id].Base:= TBase.Create(Base)
         end ;
         F.Free ;
       end;

{ PSHIP?.dat }
       S := FindFile(SubstDig(fn_PSHIP_DIS,P));
       if S <> '' then
       begin
         F:= TFileStream.Create(S,fmOpenRead);
         F.read(W,SizeOf(W));
         for I := 1 to W do begin
           New(SHIP);
           F.Read(SHIP^,SizeOf(SHIP^));
           SHIPS[SHIP^.Id]:= TShip.Create(Ship.Xship,Ship.Yship) ;
           Add(SHIPS[SHIP^.Id]);
           SHIPS[SHIP^.Id].Data:= Ship;
           LinkShip(SHIPS[SHIP^.Id]);
           SHIPS[SHIP^.Id].Trusting := 10 ;
         end ;
         F.Free ;
       end;

{ fn_TARGET_DAT.dat }
       New(SHIPXY);

       S := FindFile(SubstDig(fn_SHIPXY_DAT,P));
       If S<>'' then begin
         F:=TFileStream.Create(S,fmOPenRead);
         F.Read(SHIPXY^,SizeOf(SHIPXY^));
         F.Free ;
       end ;

       S := FindFile(SubstDig(fn_TARGET_DAT,P));
       if S <> '' then
       begin
         F:= TFileStream.Create(S,fmOpenRead);
         F.read(W,SizeOf(W));
         for I := 1 to W do begin
           New(SSHIP);
           F.Read(SSHIP^,SizeOf(SSHIP^));
           New(SHIP); FillChar(SHIP^,SizeOf(SHIP^),0);
           with SHIP^ do begin
             ID    := SSHIP^.Id ;
             pNum  := SSHIP^.pNum ;
             warp  := SSHIP^.warp;
             xShip := SSHIP^.xShip;
             yShip := SSHIP^.yShip;
             hull  := SSHIP^.hull;
             System.move(SSHIP^.nm,nm,20);
             if (Hull >=44)and(Hull <=46) then Acc := 2 else acc := 1 ;

             if (SShip^.Heading >= 0) and (SShip^.Heading <=360) then begin
               xWay  := Round(Acc *warp*warp*sin(DegToRad(SSHIP^.heading)));
               yWay  := Round(Acc *warp*warp*cos(DegToRad(SSHIP^.heading)));
             end else begin
               xWay := 0;
               yWay := 0;
             end ;
             {fill unknown fields}
             Masses[Id] := SHIPXY^.Data[Id].Mass;
             Mass :=Masses[Id];
             dec(Mass,Store.HULLS[hull].Mass);
             {engine}
             eng := 9 ;
             {weapon}
             wbanks:= Store.HULLS[hull].weapon;
             weapon:= 10;
             Dec(Mass,wbanks*Store.BEAMS[10].Mass);
             {f/tubes}
             tbanks := 0 ; bays := 0 ;
             tube := 10 ;
             if Store.HULLS[hull].bays>0 then begin
              {fighters}
               bays := Store.HULLS[hull].bays ;
             end else if Store.HULLS[hull].torp>0 then begin
               tbanks := Store.HULLS[hull].torp ;
               Dec(Mass,tbanks*Store.TORPS[10].Mass);
             end ;
             {crew}
             crew := Store.HULLS[hull].crew;
             eleN := 1;Dec(Mass,1);
  //           if Mass < 0 then Event('ship');
             if (Bays+tbanks)>0 then begin
               torp := Min(Store.HULLS[hull].cargo,Mass);
               Dec(Mass,torp)
             end else begin
               col := Min(Store.HULLS[hull].cargo,Mass);
               Dec(Mass,col)
             end ;
             if Mass > 0 then
             inc(eleN,Mass);

             mission := 0 ;

             {-}
             if SHIPS[Id] = nil then begin
               SHIPS[Id] := TShip.Create(Xship,Yship);
               SHIPS[ID].Data := SHIP ;
               Add(SHIPS[Id]);
               LinkShip(SHIPS[Id]);
             end else
               Dispose(SHIP);
             Dispose(SSHIP);
           end ;
         end ;
         F.Free ;
       end;
       Dispose(SHIPXY);

// KoreXX.dat
       S := FindFile(SubstDig(fn_KORE_DAT,P));
       if S <> '' then
       begin
         F:= TFileStream.Create(S,fmOpenRead);
         F.Seek(102,soFromBeginning);
         for i :=1 to MAX_MINES_NUMBER do begin
           F.read(KM,SizeOf(KM));
           if (KM.Owner=$C)  then begin
             NewMField(i,TMinefield.Create(KM.X,KM.Y,KM.Radius,7,true));
           end else if (KM.Owner <> 0) then begin
             NewMField(i,TMinefield.Create(KM.X,KM.Y,KM.Radius,KM.Owner,false));
           end ;
         end ;
         F.Free ;
       end ;
     end;
  end ;

  procedure ReadPlanets ;
  begin

  end ;

var I : integer ;
begin
     FreeAll ;
     for I := 1 to MAX_OBJECT_NUMBER do
       OBJECTS[I]:= nil;
     for I := 1 to MAX_PLANET_NUMBER do
       PLANETS[I]:= nil;
     for I := 1 to MAX_SHIP_NUMBER do
       SHIPS[I]:= nil;
     for I := 1 to MAX_STORM_NUMBER do
       StormS[I]:= nil;
     for I := 1 to MAX_Mine_NUMBER do
      AllMine[I] := nil ;

     ReadPlanets ;
     SetCurrentDir(Store.Game_directory^);
     MessScan ;
     ReadCommonData ;
     for i := 1 to MAX_RACE_NUMBER do
       Read_Data(i) ;
     Read_InternalNames ;
// correct Alliance status and PBP
     for i := 1 to MAX_RACE_NUMBER do
       PBPS.Alliances [i]:=0;
     for i := 1 to MAX_RACE_NUMBER do begin
       if  (PBPS.PBP[i] and 1024)<>0 then
         inc(PBPS.Alliances[CurrPl],1 shl (i-1)) ;
       if  (PBPS.PBP[i] and 512)<>0 then
         inc(PBPS.Alliances[i], 1 shl (CurrPl-1));
       PBPS.PBP[i] := PBPS.PBP[i] and 511;
     end ;

end ;
procedure TUniverse.StoreGameFiles;
  var I,W : word ;
      F : TFileStream ;

      GENDATA : T_GEN_DAT_DATA ;
begin
     SetCurrentDir(Store.Game_directory^);
{ PData?.dat }
     F       := TFileStream.Create( SubstDig(fn_PDATA_DAT,CurrPl),
                             fmOpenReadWrite);
     F.read(W,SizeOf(W));
     for I := 1 to MAX_PLANET_NUMBER do
       if PLANETS[i].Data <> nil then
         if PLANETS[i].Data^.pNum = CurrPl then
           F.Write(PLANETS[i].Data^,SizeOf(PLANETS[i].Data^));
     F.Free ;
{ BData?.dat}
     F:= TFileStream.Create( SubstDig(fn_BDATA_DAT,CurrPl),
                             fmOpenReadWrite);
     F.read(W,SizeOf(W));
     for I := 1 to MAX_PLANET_NUMBER do
       if PLANETS[i].Data <> nil then
         if PLANETS[i].Data^.pNum = CurrPl then
           if PLANETS[i].Base <> nil then
              F.Write(PLANETS[i].Base.Base^,SizeOf(PLANETS[i].Base.Base^));
     F.Free ;
{ PSHIP?.dat }
     F:= TFileStream.Create( SubstDig(fn_PSHIP_DAT,CurrPl),
                             fmOpenReadWrite);
     F.read(W,SizeOf(W));
     for I := 1 to MAX_SHIP_NUMBER do
       if SHIPS[i] <> nil then
         if SHIPS[i].Data <> nil then
           if SHIPS[i].Data^.pNum = CurrPl then
             F.Write(SHIPS[I].Data^,SizeOf(SHIPS[I].Data^));
     F.Free ;
{ now correct some control  files}
     Correct_Control_DAT ;
     Correct_GEN_DAT(GENDATA);
     Correct_FIZZ_BIN(GENDATA);
  end ;

function TUniverse.FindNearestObject(_X,_Y:integer;Obj:word;var ObjId:TVgap_Object):single;
var I : integer ;
    MinDisp : single ;
    TD : single ;
    TV : TVGAP_Object ;
begin
  MinDisp := 2000 ;
  For I := IndexOf(ObjId)+1 to Count-1 do begin
    TV := TVGAP_Object(Items[i]);
    if TV<> nil then
      with TV do
      if (Obj = 0 ) or (Obj = ObjType) then begin
        TD := Dist(_X,_Y);
        if MinDisp > TD then begin
          MinDisp := TD ;
          ObjId := TV;
          if TD = 0 then begin
            FindNearestObject:= MinDisp ;
            Exit ;
          end ;
        end ;
      end ;
    end ;
  FindNearestObject:=MinDisp;
end ;

procedure TUniverse.Draw(const Canvas:TCanvas;Zoom:single);
var i : integer ;
begin
  Canvas.Brush.Style := bsClear;
  Canvas.Brush.Color := clBlack;
  Canvas.FillRect(Canvas.ClipRect);
  For I := 0 to Count-1 do
    if Items[i]<> nil then
      with TVGAP_Object(Items[i]) do
        if Visible(Canvas.ClipRect,Zoom)then
           Draw(Canvas,Zoom);
end ;

function  TUniverse.NewPlanet(I : integer;P : TPlanet):TPlanet;
begin
  Planets[i] := P ; Add(P); newPlanet := P;
  P.PlanetName := Store.PlanetNames[i];
end ;
function  TUniverse.NewShip(I:integer;S:TShip):TShip;
begin
  Ships[i] := S ; Add(S);  NewShip := S
end ;
function  TUniverse.NewMField(I:integer;S:TMinefield):TMinefield;
begin
  AllMine[i] := S ; Add(S);  NewMField := S
end ;
function  TUniverse.NewStorm(I:integer;S:TIonStorm):TIonStorm;
begin
  Storms[i] := S ; Add(S);  NewStorm := S
end ;
function  TUniverse.NewUFO(I:integer;S:TUFO):TUFO;
begin
  UFOS[i] := S ; Add(S);  NewUFO := S
end ;
function  TUniverse.NewObject(I:integer;O:TVGAP_Object):TVGAP_Object;
begin
  Objects[i] := O ; Add(O);  NewObject:= O
end ;

function TUniverse.FindFile(const S : string):string;
var paths : string ;
begin
  paths := '' ;
  if TempDirectory<> nil then paths := TempDirectory^+';';
  paths := paths+Store.Game_Directory^+';'+ Store.Planets_Directory^;
  result := FileSearch(S,paths);
end;
destructor TUniverse.Destroy ;
begin
  if TempDirectory <> nil then DisposeStr(TempDirectory);
  inherited Destroy ;
end ;


constructor TGameStore.Create (const GameDir,PlanDir :string) ;

procedure CreateConfig;
var F : text ;
    FF : TFileStream ;
    S : String ;
    St : TStringList ;
    Stt : TStringList ;
    reader : TVGAPMessageReader ;
begin
//     SetCurrentDir(Store.Game_directory^);
     S := FindFile(SubstDig(fn_Mess_DAT,CurrPl));
     if S <> '' then begin
       FF:= TFileStream.Create(S,fmOpenRead);
       reader := TVGAPMessageReader.Create(FF);
       Stt := TStringList.Create ;
       St:= TStringList.Create ;
       repeat reader.GetNewMess(St);
         S := St[0];
         SetLength(S,8);
         if S='(-g0000)' then begin
           St.Delete(0);
           Stt.AddStrings (St)
         end;
       until reader.CurrMess=0;
       St.destroy ;
       Stt.SaveToFile(Game_directory^+'\econfig.txt');
       Stt.free ;
       reader.destroy ;
     end
end ;

var Complete : boolean ;
    T : TTemplateStore ;
    FBuf : PCharArray ;
    F : TFileStream ;
begin
  inherited Create ;
  Complete := False ;
  try
  if GameDir[length(GameDir)]<>'\' then
    Game_Directory := NewStr(GameDir+'\')
  else
    Game_Directory := NewStr(GameDir);

  if PlanDir[length(PlanDir)]<>'\' then
    Planets_Directory := NewStr(PlanDir+'\')
  else
    Planets_Directory := NewStr(PlanDir);
{}
{ ReadConfig econfig}
  FBuf := nil ; T := nil ;
  if FindFile('econfig.txt')='' then begin
    CreateConfig;
  end ;
  if FindFile('econfig.txt')<>'' then
  Try
     F := TFileStream.Create(FindFile('econfig.txt'),fmOpenRead);
     T := GetConfigTemplate ;
     GetMem(FBuf,F.Size);
     F.Read(FBuf^,F.Size);
     BasePointer := @Config ;
     T.ApplyTemplate(FBuf,F.Size);
     FreeMem(FBuf,F.Size); FBuf := nil ;
     T.Free ; T := nil ;
  finally
     if FBuf <> nil then
       FreeMem(FBuf,F.Size);
     F.Free ;
     if T <> nil then T.Free ;
  end ;
{}
  ClimatTypes[5] := NewStr('Arctic');
  ClimatTypes[4] := NewStr('Arctic');
  ClimatTypes[3] := NewStr('Cool');
  ClimatTypes[2] := NewStr('Warm');
  ClimatTypes[1] := NewStr('Tropic');
  ClimatTypes[0] := NewStr('Dessert');

    GovnmType[0]:= NewStr('?????');
    GovnmType[1]:= NewStr('Anarchy');
    GovnmType[2]:= NewStr('Pre-Tribal');
    GovnmType[3]:= NewStr('Early Tribal');
    GovnmType[4]:= NewStr('Tribal');
    GovnmType[5]:= NewStr('Communism');
    GovnmType[6]:= NewStr('Feudal');
    GovnmType[7]:= NewStr('Reresentative');
    GovnmType[8]:= NewStr('Participatory');
    GovnmType[9]:= NewStr('Unity');

    Nation[0]:= NewStr('?????');
    Nation[1]:= NewStr('Humanoid');
    Nation[2]:= NewStr('Bovinoid');
    Nation[3]:= NewStr('Reptilian');
    Nation[4]:= NewStr('Avian');
    Nation[5]:= NewStr('Amorphous');
    Nation[6]:= NewStr('Insectoid');
    Nation[7]:= NewStr('Amphibian');
    Nation[8]:= NewStr('Ghipsoldal');
    Nation[9]:= NewStr('Siliconoid');

  Complete := Read_RaceNames ;
  Complete := Complete and Read_PlanetsNames;
  finally
    if not Complete then Fail;
    if Game_Directory = nil then Fail ;
    if Planets_Directory = nil then Fail ;
  end ;
end ;

function TGameStore.FindFile(const S : string):string;
begin
  if  FileExists(Game_Directory^+S)then
     FindFile :=Game_Directory^+S
  else if FileExists(Planets_Directory^+S)then
     FindFile :=Planets_Directory^+S
  else FindFile:= '' ;
end ;

function TGameStore.Read_RaceNames:boolean ;
var I,J : word ;
    F : TFileStream ;
    S : string ;
const Lengths : array[0..2] of word = (
      LONG_RACE_NAME_LENGTH ,
      MIDDLE_RACE_NAME_LENGTH,
      SHORT_RACE_NAME_LENGTH );
begin
   Read_RaceNames := False ;
   S := FindFile(fn_RACE_NM);
   if S = '' then Exit ;
   Read_RaceNames := true ;
   F:= TFileStream.Create(S,fmOpenRead);
   for J := 0 to 2 do begin
     SetLength(S,Lengths[j]);
     RaceName[j][0]:= NewStr('???');
     for I := 1 to MAX_Race_Number do begin
         F.Read(S[1],Length(S));
         RaceName[j][i]:= NewStr(Trim(S));
     end ;
   end;
   F.Free ;
   F:= TFileStream.Create(FindFile(fn_HULLSPEC_DAT),fmOpenRead);
   F.Read(HULLS,SizeOf(HULLS));
   F.Free ;
   F:= TFileStream.Create(FindFile(fn_ENGSPEC_DAT),fmOpenRead);
   F.Read(ENGS,SizeOf(ENGS));
   F.Free ;
   F:= TFileStream.Create(FindFile(fn_BEAMSPEC_DAT),fmOpenRead);
   F.Read(BEAMS,SizeOf(BEAMS));
   F.Free ;
   F:= TFileStream.Create(FindFile(fn_TORPSPEC_DAT),fmOpenRead);
   F.Read(TORPS,SizeOf(TORPS));
   F.Free ;
end ;


{Читалка-затычка}

  function TGameStore.Read_PlanetsNames:boolean;
  var I : word ;
      F : TFileStream ;
      S : string;
  begin
     Read_PlanetsNames := False ;
     S := FindFile('PLANET.NM');
     if S = '' then Exit ;
     Read_PlanetsNames := true ;
     F:= TFileStream.Create(S,fmOpenRead);
     SetLength(S,MIDDLE_RACE_NAME_LENGTH);
     for I := 1 to MAX_PLANET_NUMBER do begin
       F.Read(S[1],MIDDLE_RACE_NAME_LENGTH);
       PlanetNames[i] := NewStr(Trim(S));
     end ;
     F.Free ;
  end ;
 destructor TGamestore.Destroy ;
 var I : integer ;
   procedure DisposePArray(P : PPstringArray;_Fr,_To:integer);
   var I : integer ;
   begin
     for i := _Fr to _To do
       if P^[i] <> nil then
         DisposeStr(P^[i])
   end ;

 begin
   DisposePArray(PPStringArray(@PlanetNames),1,MAX_PLANET_NUMBER);
   DisposePArray(PPStringArray(@ClimatTypes),0,5);
   DisposePArray(PPStringArray(@Nation),0,9);
   DisposePArray(PPStringArray(@GovnmType),0,9);

   for i := 0 to 2 do
     DisposePArray(PPStringArray(@RaceName[i]),0,11);

  if Game_Directory <> nil then
    DisposeStr(Game_Directory );
  if Planets_Directory <> nil then
    DisposeStr(Planets_Directory );
   inherited Destroy ;
 end ;

{--------------------------------------------------------}
procedure TUniverse.Correct_Control_DAT;
var i : integer ;
    Control : T_CONTROL_DAT ;
    F : TFileStream ;
begin
  F:= TFileStream.Create( SubstDig(fn_CONTRL_DAT,CurrPl),
                             fmOpenReadWrite);
  F.Read(Control,SizeOf(Control));
  F.Seek(0,soFromBeginning);
  for i := 1 to 500 do begin
    Control.ShipsCRC[i] := 0 ;
    if SHIPS[i]<>nil then
      if Ships[i].Data.pNum = CurrPl then
        Control.ShipsCRC[i] :=
          summ(Ships[i].Data^,SizeOf(Ships[i].Data^));
  end ;
  for i := 1 to 500 do begin
    Masses[i]:= 0;
    Control.PlanetsCRC[i] := 0 ;
    Control.BasesCRC[i] := 0 ;
    if Planets[i]<>nil then
      if Planets[i].Data <> nil then
      if Planets[i].Data.pNum = CurrPl then begin
        Control.PlanetsCRC[i] :=
          summ(Planets[i].Data^,SizeOf(Planets[i].Data^));
        if Planets[i].Base <> nil then
          Control.BasesCRC[i] :=
            summ(Planets[i].Base.Base^,SizeOf(Planets[i].Base.Base^));
      end ;
  end ;
  F.Write(Control,SizeOf(Control));
  F.Free ;
end ;

procedure TUniverse.Correct_FIZZ_BIN(var GENDAT : T_GEN_DAT_DATA);
var F : TFileStream ;
    DATA: T_FIZZ_BIN_DATA;
begin
  F:= TFileStream.Create( 'fizz.bin',fmOpenReadWrite);
  F.Read(DATA,SizeOf(DATA));
  F.Seek(0,soFromBeginning);
  DATA.CRCS[CurrPL].S_CRC := GENDAT.CRCS.S_CRC+667;
  DATA.CRCS[CurrPL].P_CRC := GENDAT.CRCS.P_CRC+1667;
  DATA.CRCS[CurrPL].B_CRC := GENDAT.CRCS.B_CRC+1262;

  F.Write(DATA,SizeOf(DATA));
  F.Free ;
end ;

function FileCRC(const S : string):longint ;
var FF : TFileStream ;
    P : pointer ;
    W : Longint ;
begin
  FF:= TFileStream.Create( SubstDig(S,CurrPl),
                             fmOpenReadWrite);
  W := 0 ;
  if FF <> nil then begin
    GetMem(P,FF.Size);
    FF.Read(P^,FF.Size);
    W := summ(P^,FF.Size);
    Freemem(p);
    FF.Free ;
  end ;
  FileCRC := W ;
end ;

procedure TUniverse.Correct_GEN_DAT(var Data : T_GEN_DAT_DATA );
var F : TFileStream ;
begin
  F:= TFileStream.Create( SubstDig(fn_GEN_DAT,CurrPl),
                             fmOpenReadWrite);
  F.read(Data,SizeOf(Data));
{correction}
  Data.CRCS.P_CRC := FileCRC(fn_PDATA_DAT)+FileCRC(fn_PDATA_DIS);
  Data.CRCS.S_CRC := FileCRC(fn_PSHIP_DAT)+FileCRC(fn_PSHIP_DIS);
  Data.CRCS.B_CRC := FileCRC(fn_BDATA_DAT)+FileCRC(fn_BDATA_DIS);
  F.Seek(0,soFromBeginning);
  F.Write(Data,SizeOf(Data));
  F.Free ;
end ;

end.

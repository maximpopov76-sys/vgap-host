unit RunHost;

interface
uses VGAP_DTA,VGAP_Universe,Useful,{NewGame,}windows,FileCtrl,
      VGAP_CNS,SysUtils,Classes,Forms,VGAP_TPS,GamesInfo;

procedure Run_Host(Universe : TUniverse;Host_batchfile:TStrings) ;
procedure Run_VPA(Universe : TUniverse;VPA_batchfile:TStrings);
{procedure Make_TRN_File(Universe : TUniverse) ;}

const TestHostDir = 'TESTHOST\';

implementation

function TrS(const S : string):string;
begin
  if S[length(S)]='\' then TrS := Copy(S,1,Length(S)-1)
  else TrS := S ;
end ;
const NUKFC : array [1..3] of char = 'NUK';
const MOOFC : array [1..3] of char = 'MOO';
const DULLNAME : array[1..20] of char = 'Dull                ';
const GEN_SAMPLE : array [0..20*11-1]of byte = (
$5C,$53,$54,$50,$69,$73,$66,$64,$6B,$53,$4F,$74,
$60,$4B,$6B,$63,$7F,$61,$6F,$6A,$63,$70,$78,$5E,$66,$71,$69,$5A,
$6E,$4F,$66,$6F,$74,$5F,$58,$6E,$71,$5C,$59,$6C,$57,$6A,$55,$5C,
$5F,$64,$6F,$67,$73,$4F,$6E,$53,$75,$68,$66,$78,$78,$5C,$5E,$4F,
$5E,$5F,$61,$52,$5C,$68,$57,$65,$6B,$5B,$66,$50,$78,$5D,$57,$57,
$68,$55,$5D,$69,$5C,$67,$62,$4D,$73,$69,$70,$51,$52,$58,$59,$5E,
$56,$4F,$53,$73,$60,$66,$5D,$5F,$5C,$56,$5C,$46,$79,$59,$72,$72,
$61,$5E,$2F,$39,$35,$2F,$40,$36,$2F,$24,$24,$2E,$46,$3D,$32,$48,
$30,$38,$2A,$30,$45,$21,$2B,$3C,$2B,$32,$3E,$33,$3D,$48,$41,$35,
$48,$27,$2D,$3A,$3B,$25,$3E,$44,$40,$38,$2B,$41,$38,$38,$31,$2C,
$3B,$25,$3B,$29,$2B,$2C,$2D,$41,$45,$33,$47,$45,$24,$40,$37,$39,
$36,$20,$35,$29,$31,$31,$30,$30,$45,$2B,$26,$31,$24,$24,$3C,$48,
$21,$38,$34,$20,$22,$39,$36,$40,$2C,$32,$38,$2E,$3B,$2B,$37,$29,
$40,$20,$2E,$26,$2F,$2B,$3A,$2F,$43,$3B,$26,$46,$25,$2C,$27,$2E
);


procedure Run_Host(Universe : TUniverse;Host_batchfile:TStrings) ;

var S : string ;
    I,J : integer ;
    F1 : TFileStream ;
    F2 : TFileStream ;
    BASEDATA : PBASETYPE ;
    PLANDATA : PPLANTYPE ;
    SHIPDATA : PSHIPTYPE ;
    MINES    : PMINESTYPE ;
    GenHST   : P_GEN_HST_DATA;
    SR       : TSearchRec ;
    GenDat   : P_GEN_DAT_DATA;
    TurnNumber : word ;
    W : word ;
var
  Trouble : boolean ;
  SS : string ;
  XYD :  record
             X,Y  : smallint;
             Race : smallint;
             mass : smallint ;
           end ;
begin
  {$I-}
  with Universe do begin
    New(GenDat);
    Trouble := False;
    F1 := nil ;
    Try
      F1:= TFileStream.Create( FindFile(SubstDig(fn_GEN_DAT,CurrPL)),
                             fmOpenRead);
      F1.Read(GenDat^,SizeOf(GenDat^));
    finally
      if F1 <> nil then
        F1.Free
      else begin
        Application.MessageBox('No game files found','Some troubles...',$10);
        Trouble := true ;
      end ;
    end ;
    if Trouble then Exit ;
    ForceDirectories(Store.Game_directory^+TestHostDir);
    {Lastturn/nextturn.hst}
    F2:= TFileStream.Create(Store.Game_directory^+TestHostDir+fn_LASTTURN_HST,fmCreate);
    F1:= TFileStream.Create(Store.Game_directory^+TestHostDir+fn_NEXTTURN_HST,fmCreate);
    F1.Write(GenDat^.TimeStamp,SizeOf(GenDat^.TimeStamp));
    F2.Write(GenDat^.TimeStamp,SizeOf(GenDat^.TimeStamp));

    TurnNumber := GenDat^.TurnNumber;
    F1.Write(GenDat^.TurnNumber,2);
    GenDat^.TurnNumber := 0 ;
    F2.Write(GenDat^.TurnNumber,2);
    F1.Free;F2.Free;
    {BUFF.TMP BUFFPNT.TMP}
    {XYPLAN.DAT + CreateDir if need}
    I := FindFirst( Store.Game_directory^+copy (TestHostDir,1,length(TestHostDir)-1),
               faDirectory,SR);
    FindClose(SR);
{vpa - support files}
    CpyFile(Store.Game_directory^+'vpa*.db',Store.Game_directory^+TestHostDir);
    CpyFile(Store.Game_directory^+'vpa*.ini',Store.Game_directory^+TestHostDir);
{econfig.txt}
    CpyFile(Store.Game_directory^+'econfig.txt',Store.Game_directory^+TestHostDir);
{xyplan.hst}
    CpyFile(FindFile(fn_XYPLAN_DAT),Store.Game_directory^+TestHostDir+fn_XYPLAN_HST);
{xyplan.dat & (C) }
    CpyFile(FindFile(fn_XYPLAN_DAT),Store.Game_directory^+TestHostDir);
    CpyFile(FindFile('beamspec.dat'),Store.Game_directory^+TestHostDir);
    CpyFile(FindFile('truehull.dat'),Store.Game_directory^+TestHostDir);
    CpyFile(FindFile('engspec.dat'),Store.Game_directory^+TestHostDir);
    CpyFile(FindFile('torpspec.dat'),Store.Game_directory^+TestHostDir);
    CpyFile(FindFile('hullspec.dat'),Store.Game_directory^+TestHostDir);
    CpyFile(FindFile('planet.nm'),Store.Game_directory^+TestHostDir);
    CpyFile(FindFile(fn_RACE_NM),Store.Game_directory^+TestHostDir);
    for i := 1 to 11 do begin
      inc(GenDat.p[i].fs,GenDat.p[i].cs);
    end ;
//gamefiles!!!!!!!!!!!!!!
{bdata.hst + PData.HST}
    {Create Empty ones}
       F1:= TFileStream.Create(Store.Game_directory^+TestHostDir+fn_BDATA_HST,fmCreate);
    I := $FFF8 ;
    F1.Write(i,2); New(BASEDATA);FillChar(BASEDATA^,SizeOf(BASEDATA^),#0);
    for i := 1 to MAX_PLANET_NUMBER do begin
      BASEDATA^.Id := i ; F1.Write(BASEDATA^,SizeOf(BASEDATA^));
    end ;
    I := TurnNumber ;F1.Write(i,2); {empty BDATA.HST complete};

    F2:= TFileStream.Create(Store.Game_directory^+TestHostDir+fn_PDATA_HST,fmCreate);
    I := $FFF8 ;
    F2.Write(i,2); New(PLANDATA);FillChar(PLANDATA^,SizeOf(PLANDATA^),#0);
    System.MOVE(PLANDATA^.FCODE,
         NUKFC,
         3);
    for i := 1 to MAX_PLANET_NUMBER do begin
      PLANDATA^.Id := i ;
      F2.Write(PLANDATA^,SizeOf(PLANDATA^));
    end ;
    {Fill them all...}
    for I := 1 to MAX_PLANET_NUMBER do
      if PLANETS [i] <> nil then
        with Planets[i] do begin
          if DATA <> nil then begin
            F2.Seek(2+(DATA^.ID-1)*Sizeof(DATA^),soFromBeginning        );
            if Data^.bStarbase =0 then
              F2.Write(Data^,Sizeof(DATA^))
            else begin
              {correct build starbase command}
              System.Move(Data^,PlanData^,SizeOf(PlanData^));
              inc(PlanData.eleT,402);
              inc(PlanData.eleD,120);
              inc(PlanData.eleM,340);
              inc(PlanData.money,900);
              PlanData^.bStarbase := 0 ;
              F2.Write(PlanData^,Sizeof(DATA^))
            end ;
          end ;
          if BASE<> nil then begin
            F1.Seek(2+(BASE.BASE^.ID-1)*Sizeof(BASE.BASE^),soFromBeginning      );
            if Base.Base^.workonshipID = 0 then
              F1.Write(BASE.BASE^,Sizeof(BASE.BASE^))
            else begin
              {correct FixShip command}
              System.Move(BASE.BASE^,BASEDATA^,Sizeof(BASE.BASE^));
              BASEDATA.workonshipId := 0 ;
              F1.Write(BASEDATA^,Sizeof(BASE.BASE^))
            end ;
          end ;
        end ;
    F1.Destroy ; F2.Destroy ;
    Dispose(BASEDATA);
    Dispose(PLANDATA);      {filled PDATA.HST complete};
    {ships.hst}
    F1:= TFileStream.Create(Store.Game_directory^+TestHostDir+fn_SHIP_HST,fmCreate);
    I := $0 ;
    F1.Write(i,2); New(SHIPDATA);FillChar(SHIPDATA^,SizeOf(SHIPDATA^),#0);
    System.MOVE(MOOFC,SHIPDATA^.FCODE,3);
    System.MOVE(DULLNAME,SHIPDATA^.nm,20);
    for i := 1 to MAX_SHIP_NUMBER do begin
      SHIPDATA^.Id := i ; F1.Write(SHIPDATA^,SizeOf(SHIPDATA^));
    end ;
    // count all ships
    {Fill them all...}
    for I := 1 to MAX_SHIP_NUMBER do
      if SHIPS [i] <> nil then

        with SHIPS[i] do begin
          if DATA <> nil then begin
            dec(GenDat.p[DATA^.pNum].fs);
            F1.Seek(2+(DATA^.ID-1)*Sizeof(SHIPDATA^),soFromBeginning        );
            System.Move(Data^,SHIPDATA^,Sizeof(SHIPDATA^));
            inc(SHIPDATA^.eleN,SHIPDATA^.unN);
            inc(SHIPDATA^.eleM,SHIPDATA^.unM);
            inc(SHIPDATA^.eleD,SHIPDATA^.unD);
            inc(SHIPDATA^.eleT,SHIPDATA^.unT);
            inc(SHIPDATA^.Col,SHIPDATA^.unCol);
            inc(SHIPDATA^.eleS,SHIPDATA^.unS);

            F1.Write(SHIPDATA^,Sizeof(SHIPDATA^));
          end ;
        end ;
// fill the rest ships with dumb!
    FillChar(SHIPDATA^,SizeOf(SHIPDATA^),#0);
    System.MOVE(MOOFC,SHIPDATA^.FCODE,3);
    System.MOVE(DULLNAME,SHIPDATA^.nm,20);
    with SHIPDATA^ do begin
//      xShip := 1617 ;
//      yShip := 1502 ;
      eng := 1;
      hull := $0F;
      crew := 2 ;
    end ;
    i := 1 ;
    while (i <= MAX_SHIP_NUMBER) do begin
      if (SHIPS [i] = nil) then begin
        SHIPDATA^.pNum := 12;
        J := 1;
        while j <=11 do begin
          if GenDat.p[j].fs > 0 then begin
            dec(GenDat.p[j].fs);
            SHIPDATA^.pNum := j;
            j := 11 ;
          end;
          inc(j);
        end ;
        if SHIPDATA^.pNum = 12 then i := MAX_SHIP_NUMBER
        else begin
          SHIPS[i]:= TShip.Create(SHIPDATA^.xShip,SHIPDATA^.yShip);
          New(SHIPS[i].Data);
          masses[i] := $1e ;
          SHIPDATA^.Id := i ;
          System.Move(SHIPDATA^,SHIPS[i].Data^,sizeof(SHIPDATA^));
          F1.Seek(2+(i-1)*Sizeof(SHIPDATA^),soFromBeginning);
          F1.Write(SHIPDATA^,Sizeof(SHIPDATA^));
        end ;
      end;
      inc(i);
    end ;
    Dispose(SHIPDATA);

    F1.Destroy ;
    {mines.hst}
    F1:= TFileStream.Create(Store.Game_directory^+TestHostDir+fn_MINES_HST,fmCreate);
    New(MINES);
    for i := 1 to MAX_MINES_NUMBER do begin
      FillChar(MINES^,SizeOf(MINES^),#0);
      if AllMine[I] <> NIL then begin
        Mines^.X := AllMine[I].Center.X;
        Mines^.Y := AllMine[I].Center.Y;
        Mines^.R := AllMine[I].Owner;
        Mines^.Z := AllMine[I].MineNumber;
        if AllMine[I].Web then
          Mines^.W := 1
        else
          Mines^.W := 0;
      end;
//   X,Y,r :smallint;
//   Z : longint;
//   W:smallint;

      F1.Write(MINES^,SizeOf(MINES^));
    end ;
    Dispose(MINES);
    F1.Destroy;
    {GEN.hst}
    New(GenHst);FillChar(GenHst^,SizeOf(GenHst^),#0);
    System.Move(GEN_SAMPLE,GenHST^.SelfGen1,SizeOf(GEN_SAMPLE));
    for i:=1 to 11 do
      GenHst^.racePresent[i] := 1 ;

    F1:= TFileStream.Create(Store.Game_directory^+TestHostDir+fn_GEN_HST,fmCreate);
    F1.Write(GenHst^,SizeOf(GenHst^));
    Dispose(GenHst);
    F1.Free;

    F1:= TFileStream.Create(Store.Game_directory^+TestHostDir+fn_HCONFIG_HST,fmCreate);
    F1.Write(Store.CONFIG,SizeOf(Store.CONFIG));
    F1.Free;
    F1:= TFileStream.Create(Store.Game_directory^+TestHostDir+'oldfig.hst',fmCreate);
    F1.Write(Store.CONFIG,SizeOf(Store.CONFIG));
    F1.Free;
  {GRAY.HST}
    F1:= TFileStream.Create(Store.Game_directory^+TestHostDir+fn_Gray_hst,fmCreate);
    W := 0 ;
    for i := 1 to 500 do
      F1.Write(W,2); // Expirience point
    for i := 1 to 50*8 do
      F1.Write(W,2); // Ion storm data

// PBP info
    for i := 1 to 11 do begin
      F1.Write(PBPS.PBP[i],2); // Ion storm data
    end ;
// Aliance info
    for i := 1 to 11 do begin
      F1.Write(PBPS.Alliances[i],2); // Alliance info
    end ;
    F1.Free;
// ShipsXY.hst
    F1:= TFileStream.Create(Store.Game_directory^+TestHostDir+'ShipXY.hst',fmCreate);
    for i := 1 to 500 do begin
        if  SHIPS[i] <> nil  then begin
          XYD.x := SHIPS[i].Data.xShip;
          XYD.y := SHIPS[i].data.yShip;
          XYD.race := SHIPS[i].data.pNum;
          XYD.mass := Masses[SHIPS[i].Data.ID];
        end else begin
          XYD.x := 0;
          XYD.y := 0;
          XYD.race := 0;
          XYD.mass := 0;
        end ;
        F1.Write(XYD,SizeOf(XYD)); // Alliance info
      end ;
    F1.Free;
  {init.tmp}
{
    F1:= TFileStream.Create(Store.Game_directory^+TestHostDir+fn_Init_tmp,fmCreate);
    W := 1 ;
    for i := 1 to 11 do
      F1.Write(W,2);
    F1.Free;
}
  {that's all folks!!!!!!!}
  {Making the batch file}
    if not fileexists(Store.Game_directory^+TESTHOSTDIR+'host.bat')then begin
      // create host.bat file
      F1:= TFileStream.Create(Store.Game_directory^+TESTHOSTDIR+'host.bat',fmCreate);
      SS :=Store.Game_directory^;
      for i := 0 to HOST_batchfile.Count-1 do begin
        WriteStr(F1, ReplaceStr(
             ReplaceStr(
             ReplaceStr(HOST_batchfile[i],'$(GAME_DIR)',copy (SS,1,length(SS)-1))
             ,'$(HOST_DIR)',Copy(Store.Planets_Directory^,1,length(Store.Planets_Directory^)-1))
             ,'$(RACE)',SubstDig('%d',CurrPl)));
      end ;
      F1.Destroy ;
    end ;
    S := '' ;
    F1 := TFileStream.Create(Store.Game_directory^+'fizz.bin',fmOpenRead);
    S :=Store.Game_directory^+TESTHOSTDIR+'init.tmp';
    if FileExists(S) then begin
       F2 := TFileStream.Create(S,fmOpenRead);
       if FileGetDate(F1.Handle)>FileGetDate(F2.Handle) then
         S := '1'
       else
         S := ' ' ;
       F2.free ;
    end else
       S := '1' ;
    F1.Free ;
    Dispose(GenDat);
//    Application.MessageBox('Now!','',0);
    ExecuteFile(Store.Game_directory^+TESTHOSTDIR+'host.bat',
                format('%d %s %s %s',[CurrPl,TrS(Store.Game_Directory^),
                                     TrS(Store.Planets_Directory^),S]),
                Store.Planets_Directory^,1
               );
  end ;
end ;
(*
procedure Make_TRN_File(Universe : TUniverse) ;
var T : TStringList ;
    F1 : TFileStream ;
    I,J,K : integer;
    Buf : array [0..1024] of char ;
begin
  T := TStringList.Create ; T.Sorted := False ;
  I := GetPrivateProfileSection(
        'MakeTRN',      // address of section name
        Buf,    // address of return buffer
        1024,   // size of return buffer
        PChar(NewOpenGame.Ini.FileName));
  if I = 0 then begin
    StrCopy( 'rem it''s a sample file to create TRN' + #$0d#$0a+
        'rem %1 - Game directory,%2 - race,%3 - host directory' + #$0d#$0a+
        'CD %3' + #$0d#$0a+
        'MakeTurn %1' + #$0d#$0a+
        'CD %1' + #$0d#$0a#$00,Buf
     );
     I := StrLen(Buf);
  end else begin
    K := 0 ;
    for j := 1 to I do if Buf[j]=#0 then inc(K);
    inc(I,k);
    for j := i-k downto 1 do
      if Buf[j]=#0 then begin
        Buf[j+k] := #$0a ; dec(k);
        Buf[j+k] := #$0d ;
      end else
        Buf[j+k] := Buf[j];
    dec(i);
  end ;
  F1:= TFileStream.Create(Universe.Store.Game_directory^+'mktrn.bat',fmCreate);
  F1.Write(Buf,I) ;
  F1.Free ;
  with Universe.Store do
  ExecuteFile(Game_directory^+'mktrn.bat',
              SubstDig(Game_directory^+' %d',CurrPL)+
              ' '+Planets_Directory^,
              Planets_Directory^,1
             );
end ;
*)

procedure Run_VPA(Universe : TUniverse;VPA_batchfile:TStrings) ;
var F1 : TFileStream ;
    SS : string ;
    I : integer ;
begin
  with Universe do begin
    //StoreGameFiles ;
    if not fileexists(Store.Game_directory^+'vpa.bat')then begin
      // create host.bat file
      F1:= TFileStream.Create(Store.Game_directory^+'vpa.bat',fmCreate);
      SS :=Store.Game_directory^;
      for i := 0 to VPA_batchfile.Count-1 do begin
        WriteStr(F1, ReplaceStr(
             ReplaceStr(
             ReplaceStr(VPA_batchfile[i],'$(GAME_DIR)',TrS(Store.Game_directory^))
             ,'$(HOST_DIR)',TrS(Store.Planets_Directory^))
             ,'$(RACE)',SubstDig('%d',CurrPl)));
      end ;
      F1.Destroy ;
    end ;

    ExecuteFile(Store.Game_directory^+'VPA.bat',
                format('%d %s %s',[CurrPl,TrS(Store.Game_directory^),TrS(Store.Planets_Directory^)]),
                Store.Planets_Directory^,1
               );
  end
end ;
end.

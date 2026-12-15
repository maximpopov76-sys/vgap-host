unit GamesInfo;
interface
uses comctrls,IniFiles,SysUtils,Classes;
// load and store games Inifiles
// Working with TListView controls

function GetGameList(Ini : TIniFile;List:TListView):integer;
function StoreGameList(Ini : TIniFile;List:TListView):integer;

procedure WriteIniSection(Ini : TIniFile  ;Sect: string;List:TStrings);
procedure ReadIniSection(Ini : TIniFile;Sect: string;List:TStrings);
procedure WriteStr(F:TFileStream;S:string);

implementation

procedure WriteStr(F:TFileStream;S:string);
var i : integer;
begin
  S := S + #13 + #10 ;
  for i := 1 to length(S) do
  F.Write(S[i],1);
end ;

procedure ReadIniSection(Ini : TIniFile;Sect: string;List:TStrings);
var S : String ;
    I : integer;
begin
  List.Clear;
  for i :=0 to 20 do begin
     S := Ini.ReadString(Sect,Format('%d',[i]),'$');
     if S <> '$' then  List.Add(S);
  end ;
end ;

procedure WriteIniSection(Ini : TIniFile  ;Sect: string;List:TStrings);
var I : integer ;
begin
  ini.EraseSection(Sect);
  for i := 1 to List.Count do
    Ini.WriteString(Sect,Format('%d',[i]), List[i-1]);
end;

const
      cns_GameSection = 'Games' ;
//var VgapFileName :string = cns_IniFileName;
function GetGameList(Ini : TIniFile;List:TListView):integer;
var S : string ;
    I : integer ;
begin
  if Ini <> nil then begin
    List.Items.Clear;
    for I :=0 to 20 do begin
      S := Ini.ReadString(cns_GameSection,Format('Name%d',[i]),'');
      if S <> '' then
      with List.Items.Add do
      begin
        Caption := S ;
        SubItems.Add(Ini.ReadString(cns_GameSection,Format('Race%d',[i]),''));
        SubItems.Add(Ini.ReadString(cns_GameSection,Format('Game%d',[i]),''));
        SubItems.Add(Ini.ReadString(cns_GameSection,Format('Host%d',[i]),''));
      end
    end ;
  end ;
end ;

function StoreGameList(Ini : TIniFile;List:TListView):integer;
var
    I : integer ;
begin
  if Ini <> nil then begin
    ini.EraseSection(cns_GameSection);
    for I :=0 to List.Items.Count-1 do begin
      with List.Items[i] do
      begin
        Ini.WriteString(cns_GameSection,Format('Name%d',[i]),Caption);
        Ini.WriteString(cns_GameSection,Format('Race%d',[i]),SubItems[0]);
        Ini.WriteString(cns_GameSection,Format('Game%d',[i]),SubItems[1]);
        Ini.WriteString(cns_GameSection,Format('Host%d',[i]),SubItems[2]);
      end
    end ;
  end ;
end ;

end.

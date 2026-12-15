unit THost;

interface

uses
  Windows, Messages, SysUtils, Classes, Graphics, Controls, Forms, Dialogs,
  ComCtrls,IniFiles,FileCtrl,
  GamesInfo, ExtCtrls, StdCtrls, ActnList, ToolWin,
  VGAP_Universe,RunHost,VGAP_Dta,Useful, Menus, Buttons;

type
  THostMain = class(TForm)
    ListView1: TListView;
    Panel1: TPanel;
    ActionList1: TActionList;
    Run_Host: TAction;
    Del_Game: TAction;
    New_Game: TAction;
    Run_Vpa: TAction;
    Calk_PTScore: TAction;
    Panel2: TPanel;
    Host_run_menu: TPopupMenu;
    N1turn1: TMenuItem;
    N2turn1: TMenuItem;
    Vpa_menu: TPopupMenu;
    Currentturn1: TMenuItem;
    Vpa1turn1: TMenuItem;
    Vpa2turn1: TMenuItem;
    Host_1: TAction;
    Vpa_1: TAction;
    Vpa_2: TAction;
    Button1: TButton;
    Button2: TButton;
    Button4: TButton;
    Panel3: TPanel;
    GroupBox1: TGroupBox;
    Label1: TLabel;
    Label2: TLabel;
    Label3: TLabel;
    Label4: TLabel;
    Game_Name: TEdit;
    Game_Dir: TEdit;
    Game_Host: TEdit;
    Game_race: TComboBox;
    BitBtn1: TBitBtn;
    BitBtn2: TBitBtn;
    Panel4: TPanel;
    Panel5: TPanel;
    ToolBar2: TToolBar;
    ToolButton6: TToolButton;
    ToolButton7: TToolButton;
    ToolButton2: TToolButton;
    procedure FormCreate(Sender: TObject);
    procedure Run_HostExecute(Sender: TObject);
    procedure ListView1SelectItem(Sender: TObject; Item: TListItem;
      Selected: Boolean);
    procedure New_GameExecute(Sender: TObject);
    procedure ListView1Change(Sender: TObject; Item: TListItem;
      Change: TItemChange);
    procedure Game_NameChange(Sender: TObject);
    procedure Game_DirChange(Sender: TObject);
    procedure Game_HostChange(Sender: TObject);
    procedure Game_raceChange(Sender: TObject);
    procedure ToolButton2Click(Sender: TObject);
    procedure Del_GameExecute(Sender: TObject);
    procedure FormClose(Sender: TObject; var Action: TCloseAction);
    procedure Host_1Execute(Sender: TObject);
    procedure BitBtn1Click(Sender: TObject);
    procedure BitBtn2Click(Sender: TObject);
    procedure Run_VpaExecute(Sender: TObject);
  private
    Changed : boolean ;
    VPA_batfile : TStrings;
    HOST_batfile: TStrings;
    { Private declarations }
    procedure Run_Host_Tail(const Tail : string);
    procedure Run_VpaTail(Tail : string);
  public
    { Public declarations }
  end;

var
  HostMain: THostMain;

implementation

{$R *.DFM}

procedure THostMain.FormCreate(Sender: TObject);
var Ini:TIniFile;
    S,IName : string ;
    I,W,Code : integer;
begin
  Caption := Application.Title;
  IName := ExtractFilePath(ParamStr(0))+'vgap.ini';
  Ini := TIniFile.Create  (IName);
  GetGameList(ini,ListView1);
  S := Ini.ReadString('Options','WinPos','');
  i := 0 ;
  //[Top,Left,width,height]
  Val(GetNextPar(S,i),W,Code); if Code = 0 then Top := W ;
  Val(GetNextPar(S,i),W,Code); if Code = 0 then Left := W ;
  Val(GetNextPar(S,i),W,Code); if Code = 0 then Width := W ;
  Val(GetNextPar(S,i),W,Code); if Code = 0 then Height := W ;
  i := 0 ;
  S := Ini.ReadString('Options','Columns','');
  Val(GetNextPar(S,i),W,Code); if Code = 0 then ListView1.Columns[0].Width:= W ;
  Val(GetNextPar(S,i),W,Code); if Code = 0 then ListView1.Columns[1].Width := W ;
  Val(GetNextPar(S,i),W,Code); if Code = 0 then ListView1.Columns[2].Width := W ;
  Val(GetNextPar(S,i),W,Code); if Code = 0 then ListView1.Columns[3].Width := W ;
  i := 0 ;
  //[Top,Left,width,height]
// now read bat-files
  Host_batfile := TStringList.Create;
  VPA_batfile := TStringList.Create;
//  ini.ReadSectionValues('HOST_batch',Host_batfile);

  ReadINiSection(Ini,'VPA_batch',VPA_batfile);
  if VPA_batfile.Count = 0 then
  with VPA_batfile do begin
    Add('set GAMEDIR=$(GAME_DIR)');
    Add('set RACE=$(RACE)');
    Add('if not exist %GAMEDIR%\*.RST goto runvpa');
    Add('unpack35 %GAMEDIR%');
    Add('if exist UFO4VPA.EXE ufo4vpa.exe %RACE% %GAMEDIR%');
    Add(':runvpa');
    Add('vpa %RACE% %GAMEDIR%');
    Add('echo Yess! > %GAMEDIR%\newturn.');
  end ;

  ReadINiSection(Ini,'HOST_batch',HOST_batfile);

  Ini.Destroy;
  if HOST_batfile.Count = 0 then
  with HOST_batfile do begin
    Add('set GAMEDIR=$(GAME_DIR)');
    Add('set RACE=$(RACE)');
    Add('if not exist %GAMEDIR%\newturn. goto runvpa');
    Add('del %GAMEDIR%\newturn.');
    Add('maketurn %GAMEDIR%');
    Add('copy %GAMEDIR%\*.TRN %GAMEDIR%\TESTHOST');
    Add('host %GAMEDIR%\TESTHOST');
    Add('unpack35 %GAMEDIR%\TESTHOST');
    Add(':runvpa');
    Add('vpa %RACE% %GAMEDIR%\TESTHOST');
    Add('echo Yess! > %GAMEDIR%\testhost\newturn.');
  end ;
  Changed := false ;
end;
procedure THostMain.Run_Host_Tail(const Tail : string);
var Store : TGameStore;
    Universe : TUniverse ;
    Code : integer;
begin
//
//   Now load universe!
  Val(Game_Race.Text,CurrPl,Code);
  Store := TGameStore.Create(Game_Dir.Text+Tail,Game_Host.Text);
  if Store <> nil then begin
      Universe:= TUniverse.Create(Game_Dir.Text+Tail,Store);
     //
      Universe.Read;
      RunHost.Run_Host(Universe,HOST_batfile);
     //
      Universe.Destroy;
      Store.Destroy;
  end ;
end;


procedure THostMain.Run_HostExecute(Sender: TObject);
begin
  Run_Host_Tail('');
end;

procedure THostMain.ListView1SelectItem(Sender: TObject; Item: TListItem;
  Selected: Boolean);
begin
  GroupBox1.Enabled := Item <> nil;
  GroupBox1.Visible := Item <> nil;
//  ToolButton8.Enabled:= Item <> nil;
  if Item <> nil then begin
// now fill groupbox property
    Game_Name.Text := Item.Caption;
    Game_Race.Text := Item.Subitems[0];
    Game_Dir.Text := Item.Subitems[1];
    Game_Host.Text := Item.Subitems[2];
  end ;
  Toolbutton2.Enabled := false;
end;



procedure THostMain.New_GameExecute(Sender: TObject);
var Item : TListItem ;
begin
  Changed := true;
  Item := ListView1.Items.Add;
  with Item do
  begin
    Caption := '';
    Subitems.Add( Game_Race.Text);
    Subitems.Add( Game_Dir.Text);
    Subitems.Add( Game_Host.Text);
  end ;

  ListView1.ItemFocused := Item ;
  ListView1SelectItem(nil, Item,false);
end;

procedure THostMain.ListView1Change(Sender: TObject; Item: TListItem;
  Change: TItemChange);
begin
 //
  Changed := true

end;


procedure THostMain.Game_NameChange(Sender: TObject);
begin
  Toolbutton2.Enabled := true;
end;

procedure THostMain.Game_DirChange(Sender: TObject);
begin
  Toolbutton2.Enabled := true;

end;

procedure THostMain.Game_HostChange(Sender: TObject);
begin
  Toolbutton2.Enabled := true;

end;

procedure THostMain.Game_raceChange(Sender: TObject);
begin
  Toolbutton2.Enabled := true;
end;

procedure THostMain.ToolButton2Click(Sender: TObject);
var Ch : boolean;
begin
 //
  if ListView1.ItemFocused <> nil then
  with ListView1.ItemFocused do begin
// now fill groupbox property
    Ch :=
    (Game_Name.Text <> Caption) or
    (Game_Race.Text <> Subitems[0])or
    (Game_Dir.Text <> Subitems[1])or
    (Game_Host.Text <> Subitems[2]);

    if Ch then
      if Application.MessageBox ('Game property has been changed!'^M'Do you like to apply changes?',
                              'Propety changed',mb_YesNo+MB_ICONQUESTION)=IDYES
      then begin
        // apply changes
        Changed := true;
        Caption :=Game_Name.Text ;
        Subitems[0]:=Game_Race.Text ;
        Subitems[1]:= Game_Dir.Text ;
        Subitems[2]:= Game_Host.Text;
      end else begin
        Game_Name.Text := Caption;
        Game_Race.Text := Subitems[0];
        Game_Dir.Text := Subitems[1];
        Game_Host.Text := Subitems[2];
      end ;
  end;
  Toolbutton2.Enabled := false;
end;


procedure THostMain.Del_GameExecute(Sender: TObject);
begin
  if ListView1.ItemFocused <> nil then
  ListView1.Items.Delete(ListView1.Items.IndexOf(ListView1.ItemFocused));
  Changed := true;
end;

procedure THostMain.FormClose(Sender: TObject; var Action: TCloseAction);
var Ini:TIniFile;
    S : string ;
begin
   S := ExtractFilePath(ParamStr(0))+'vgap.ini';
   Ini := TIniFile.Create  (S);
   StoreGameList(Ini,ListView1);
   // store window position & column sizes
   ini.WriteString('Options','WinPos',Format('%d,%d,%d,%d',[Top,Left,width,height]));
   with ListView1 do
   ini.WriteString('Options','Columns',Format('%d,%d,%d,%d',[Columns[0].Width,Columns[1].Width,Columns[2].Width,Columns[3].Width]));
   WriteIniSection(ini,'HOST_batch',HOST_batfile);
   WriteIniSection(ini,'VPA_batch',VPA_batfile);
   ini.Destroy;
   VPA_batfile.Destroy;
   HOST_batfile.Destroy;
end;

procedure THostMain.Host_1Execute(Sender: TObject);
begin
  Run_Host_Tail('\TESTHOST\');
end;

procedure THostMain.BitBtn1Click(Sender: TObject);
var S : string;
begin
  if SelectDirectory('Pick your game directory','' ,S)
  then Game_Dir.Text := S
end;

procedure THostMain.BitBtn2Click(Sender: TObject);
var S : string;
begin
  if SelectDirectory('Pick a HOST directory','' ,S)
  then Game_Host.Text := S
end;

procedure THostMain.Run_VpaTail(Tail : string);
var Store : TGameStore;
    Universe : TUniverse ;
    Code : integer;
begin
//
//   Now load universe!
  Val(Game_Race.Text,CurrPl,Code);
  Store := TGameStore.Create(Game_Dir.Text+Tail,Game_Host.Text);
  if Store <> nil then begin
      Universe:= TUniverse.Create(Game_Dir.Text+Tail,Store);
     //
      Universe.Read;

      RunHost.Run_VPA(Universe,VPA_batfile);
     //
      Universe.Destroy;
      Store.Destroy;
  end ;
end;

procedure THostMain.Run_VpaExecute(Sender: TObject);
begin
  Run_VpaTail('');
end;

end.

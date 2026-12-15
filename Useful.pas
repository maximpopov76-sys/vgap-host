unit Useful;
interface
uses SysUtils,classes,Windows,consts,ShellApi,Forms;

type TEvProc = procedure(P:TObject;I:integer;const S : string);
//     THandle = integer ;
type TTheCollection = class(TList)
    procedure FreeAll ;
  end ;

function Min(A,B:word):word ;
function Max(A,B:word):word ;
function SubstDig(const S:string;Dsc:integer):string;
function GetNextPar(S:string;var Start:integer):string;
function ReplaceStr(S,What,Where : string):string;

procedure SimpEv(P:TObject;I:integer;const S : string);
const EvProc : TEvProc = SimpEv ;
procedure CpyFile(const A,B : string);
function ExecuteFile(const FileName, Params, DefaultDir: string;
  ShowCmd: Integer): THandle;

implementation
procedure CpyFile(const A,B : string);
var AA,BB : TFileStream;
    C : string ;
    PathA : string ;
    PathB : string ;
    I :integer ;
    sr: TSearchRec;
begin
  PathA := ExtractFilePath(A);
  PathB := ExtractFilePath(B);
  I := length(A);
  C := ExtractFileName(B);

  if FindFirst(A,faAnyFile,sr)=0 then
  begin
    repeat
        AA := TFileStream.Create(PathA+SR.Name,fmOpenRead);
        if C ='' then
          BB := TFileStream.Create(PathB+SR.Name,fmCreate)
        else
          BB := TFileStream.Create(PathB+C,fmCreate);
        try
        BB.CopyFrom(AA,AA.Size);
        finally
          BB.Free ;
        end;
        AA.Free ;
    until FindNext(sr)<>0;
    Sysutils.FindClose(sr);
  end ;
end ;

procedure SimpEv(P:TObject;I:integer;const S : string);
begin
end ;

function SubstDig(const S:string;Dsc:integer):string;
begin
  SubstDig := Format(S,[Dsc]) ;
end ;
function Min(A,B:word):word ;
begin
  if A < B then Min := A else Min := B ;
end ;
function Max(A,B:word):word ;
begin
  if A < B then Max := B else Max := A ;
end ;

function TrunkStr(const S : string):string;
var I : integer ;
begin
  for i := length(S) downto 1 do
    if S[i] <> ' ' then begin
      TrunkStr := copy(S,1,i);
      Exit
    end ;
  TrunkStr := '';
end ;

function ExecuteFile(const FileName, Params, DefaultDir: string;
  ShowCmd: Integer): THandle;
var
  zFileName, zParams, zDir: array[0..79] of Char;
begin
  Result := ShellExecute(Application.MainForm.Handle, nil,
    StrPCopy(zFileName, FileName), StrPCopy(zParams, Params),
    StrPCopy(zDir, DefaultDir), ShowCmd);
end;

procedure TTheCollection.FreeAll ;
var I : integer ;
begin
  for i := 0 to Count-1 do
    TObject(Items[i]).Free;
  Clear ;
end ;

function GetNextPar(S:string;var Start:integer):string;
var i : integer;
begin
  if S <> '' then
  for i := Start+1 to length(S) do
    if IsDelimiter(' ;,',S,i)
    then begin
      GetNextPar := Copy(S,Start+1,i-Start-1);
      Start := i;
      exit;
    end;
  GetNextPar := Copy(S,Start+1,length(S)-Start);
end ;

function ReplaceStr(S,What,Where : string):string;
var Ret : string ;
    i : integer;
begin
  Ret:= S;
  repeat
   i :=Pos(What,S);
   if i > 0 then begin
     if I >1 then Ret := copy(S,1,i-1) else Ret := '';
     Ret := Ret+Where ;
     if I + Length(What)<=length(S) then Ret := Ret+copy(S,i+Length(What),length(S)-(i+Length(What))+1 );
   end ;
   S := Ret;
  until i=0 ;
  ReplaceStr := Ret ;
end ;

end.

unit reader;
{$A-}

interface
uses Classes,ComCtrls,SysUtils;

type
  TMessHead = record
    start : longword ;
    size  : WORD ;
  end ;
  TMessHeads = array[1..400]of TMessHead ;
  PMessHeads = ^TMessHeads ;

  TVGAPMessObject = class(TObject)
    procedure GetMess (S : TStrings); virtual ;
  end ;

  TVGAPMessage = class(TVGAPMessObject)
    size : word ;
    body : PByteArray;
    constructor Read(var F :TStream; _size : word );
    destructor Destroy ; override;
    procedure GetMess (S : TStrings); override ;
  end ;

  TVGAPMessageList = class(TVGAPMessObject)
    List :TList ;
    constructor read( F : TStream; Ti : TTreeNodes; Tn : TTreeNode);
    destructor destroy ;override ;
  end;

  TVGAPMessageReader = class(TObject)
    F : TStream ;
    Ss : PMessHeads ;
    W : word ;
    CurrMess:word ;
    constructor Create(_F : TStream);
    procedure   GetNewMess(S : TStrings) ;
    destructor  destroy ;override ;
  end;

procedure ReadMessage (var TV : TTreeView);

implementation

// I've got this one from win866.xlt - DN translator tab ;
const Win866_Alt :string=
  'À€ÁÂ‚ÃƒÄ„Å…Æ†Ç‡ÈˆÉ‰ÊŠË‹ÌŒÍÎŽÏÐÑ‘Ò’Ó“Ô”Õ•Ö–×—Ø˜Ù™ÚšÛ›ÜœÝÞžßŸà á¡â¢ã£ä¤å¥æ¦ç§è¨é©êªë«ì¬í­î®ï¯ðàñáòâóãôäõåöæ÷çøèùéúêûëüìýíþîÿï';

var AltToWin: array[0..255] of char ;
    WinToAlt: array[0..255] of char ;

procedure ConvertTo(body : PByteArray;size:word;oper :integer);
var i : integer;
begin
  for i := 0 to size-1 do begin
    inc(body^[i],oper); // Timo's magic!
  end ;
end ;
procedure TranslateTo(body : PByteArray;size:word; TrTab: array of char);
var i : integer;
begin
  for i := 0 to size-1 do begin
    body^[i]:= ord(TrTab[body^[i]]);
  end ;
end ;

//*****************************************************
//    !!!!!!!!!!!!TVGAPMessage!!!!!!!!!!!!!!!!!!!!!!!!!
//    constructor Read(var F :TStream, size : word );
//*****************************************************
procedure TVGAPMessObject.GetMess (S : TStrings);
begin
  S.Clear;
end ;

//*****************************************************
//    !!!!!!!!!!!!TVGAPMessage!!!!!!!!!!!!!!!!!!!!!!!!!
//    constructor Read(var F :TStream, size : word );
//*****************************************************
constructor TVGAPMessage.Read(var F :TStream; _size : word );
begin
  inherited Create ;
  size := _size ;
  GetMem(body,size+1);
  F.read(body^,size);
  body^[size]:= 0;
  ConvertTo(body,size,-13);
  TranslateTo(body,size,AltToWin);
//  DecodeToWin866(body^,size);
end ;

//*****************************************************
//    destructor Done ;
//*****************************************************
destructor TVGAPMessage.Destroy ;
begin
  FreeMem(body,size+1);
  inherited Destroy ;
end ;
//*****************************************************
//    function TVGAPMessage.GetMess
//*****************************************************
procedure TVGAPMessage.GetMess (S : TStrings);
begin
  S.SetText(@body[0]);
//  Read for next #13 character
end ;
//*****************************************************
//*****************************************************
//   TVGAPMessageList
//*****************************************************
constructor TVGAPMessageList.read( F : TStream;Ti : TTreeNodes; Tn : TTreeNode);
var W : word ;
    S : PMessHeads ;
    M : TVGAPMessage ;
    I : integer ;
begin
  if List = nil then List := TList.Create;
  F.read(W,2); // read the count of message ;
  GetMem(S,W*SizeOf(TMessHead));
  F.Read(S^,W*SizeOf(TMessHead));
  for i := 1 to W do begin
    F.Seek(S^[i].start-1,soFromBeginning);
    M := TVGAPMessage.Read(F,S^[i].size);
    Ti.AddChildObject(Tn,format('%d',[List.Add(M)]),M);
  end ;
  FreeMem(S,W*SizeOf(TMessHead));
end ;

destructor TVGAPMessageList.destroy ;
begin
  List.destroy ;
  inherited Destroy ;
end ;
//*****************************************************
//   TVGAPMessageReader
//*****************************************************
constructor TVGAPMessageReader.Create(_F : TStream);
begin
  inherited Create;
  F := _F ;
  F.read(W,2); // read the count of message ;
  GetMem(Ss,W*SizeOf(TMessHead));
  F.Read(Ss^,W*SizeOf(TMessHead));
  CurrMess := 1 ;
end;

procedure   TVGAPMessageReader.GetNewMess(S : TStrings) ;
var M : TVGAPMessage ;
begin
  F.Seek(Ss^[CurrMess].start-1,soFromBeginning);
  M := TVGAPMessage.Read(F,Ss^[CurrMess].size);
  M.getMess(S);
  M.Destroy ;
  inc(CurrMess);
  if CurrMess>W then CurrMess := 0 ;
end;

destructor  TVGAPMessageReader.destroy  ;
begin
  F.destroy ;
  FreeMem(Ss,W*SizeOf(TMessHead));
  inherited destroy ;
end;

//*****************************************************
//
//   ReadMessage
//*****************************************************
procedure ReadMessage (var TV : TTreeView);
var F  : TSearchRec ;
    Fs : TFileStream ;
    Tn : TTreeNode ;
begin
  if FindFirst('d:\planets\games\Gamma.2\MDATA*.DAT',faAnyFile,F)<>0 then exit ;
  TV.Items.Clear ;
  with TV.Items do
  repeat
    try
      Fs := TFileStream.Create('d:\planets\games\Gamma.2\'+F.Name,fmOpenRead);
      Tn := Add(nil,F.Name);
      Tn.Data := TVGAPMessageList.read(Fs,Tv.Items,Tn);
//      TV.Items.Add()
      Fs.Destroy ;
    except

    else
      ;
    end

  until FindNext (F)<>0 ;

end ;
var I : integer ;
begin
 // now fill translation table
 for i := 0 to 255 do begin
   AltToWin[i]:=chr(i) ;
   WinToAlt[i]:=chr(i) ;
 end ;
 for i := 0 to length(Win866_Alt) shr 1-1 do begin
   WinToAlt[ord(Win866_Alt[i*2+1])]:=Win866_Alt[i*2+2];
   AltToWin[ord(Win866_Alt[i*2+2])]:=Win866_Alt[i*2+1];
 end
end.

{common functions for bobsfury A Danson 2004}
{ported to Free Pascal / Linux: DOS memory copy and file search replaced
 with portable FPC equivalents.}
unit bsystem;

interface

function checkfile(filename:string):boolean;
procedure copymem(source,dest:pointer;size:word);

implementation
uses sysutils;

function checkfile(filename:string):boolean;
begin
     checkfile := FileExists(filename);
end;

procedure copymem(source,dest:pointer;size:word);
begin
     { the original used 16-bit segment/offset copies through inline asm;
       a plain Move is both correct and portable. }
     Move(PByte(source)^, PByte(dest)^, size);
end;

end.

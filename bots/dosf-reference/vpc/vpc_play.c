/********************************************************************
vpc_play.c   converted from vpcplay.bas Miikka Kangas
********************************************************************/

#include <stdio.h>
#include <stdlib.h>
#include <alloc.h>
#include <math.h>
#include <dos.h>
//#include <mem.h>
#include <assert.h>
#include <string.h>
#include <time.h>
#include <ctype.h>

//i replaced the math error handler this is important even though get
//annoying warnings.  DO NOT DELETE!!!! -Miikka
int _matherrl (struct _exceptionl *(a))
{
  if ((a)->type == DOMAIN)
	 if (!strcmp((a)->name,"sqrtl")) {
		(a)->retval = sqrtl (-((a)->arg1));
	 return 1;
	 }
  printf("unknown error\n");
  exit(1);

  return 0;
}


#include "vpc_play.h"

int has_expired(int month, int day, int year, int hidden_flag)
{
  struct date d;
  struct time t;

  getdate(&d);
  gettime(&t);

  if(hidden_flag==0)
	 printf("This program will expire %d-%d-%d.\n",month,day,year);

  if(d.da_year>year) return(1);
  if(d.da_year<year) return(0);

  //assert it is the year
  if(d.da_mon>month) return(1);
  if(d.da_mon<month) return(0);

  //assert it is the month
  if(d.da_day>day) return(1);
  if(d.da_day<day) return(0);

  //it is expiration day still ok
  if(hidden_flag==0) {
    printf("Warning: Today is the last day you can run vpc_play.exe\n");
    printf("Get an updated version off news net or a ftp site soon.\n\n");
    printf("check for new versions: alt.binaries.games.vga-planets\n");
    printf("ftp.erg.sri.com /pub/INCOMING/vga_planets.\n");
    printf("it will be called vpcMM_DD.uue for expiration MM-DD-95\n");
  }
  return(0);
}


//in case no config file or error loading config choose these figs
void default_fig()
{
  //printf("Could not find config file: Assuming host 3.00 default config\n");
  //printf("Make sure vpc_play is in the same directory as the host\n");
  //printf("or it may not use the right spec and config data\n");

  fig.recycle=75;//AS INTEGER          '% of ore recovered from colonizing ships
  fig.meteor=5;//AS INTEGER           '% odds of one large meteor impact
  fig.mine=1;//AS INTEGER             'flag mine fields yes (1) or no (0)
  fig.Alchemy=1;//AS INTEGER          'flag alchemy yes (1) or no (0)
  fig.delold=0;//AS INTEGER           'flag delete old messages yes (1)
  fig.nopassword=0;//AS INTEGER       'flag disable passwords yes (1)

  fig.gkill[0]=1; fig.gkill[1]=20; fig.gkill[2]=1; fig.gkill[3]=1;
  fig.gkill[4]=1; fig.gkill[5]=1; fig.gkill[6]=1; fig.gkill[7]=1;
  fig.gkill[8]=1; fig.gkill[9]=1; fig.gkill[10]=1;
  //(11) ;//AS INTEGER        'ground combat kill ratios
  fig.opkill[0]=1; fig.opkill[1]=10; fig.opkill[2]=1; fig.opkill[3]=1;
  fig.opkill[4]=1; fig.opkill[5]=1; fig.opkill[6]=1; fig.opkill[7]=1;
  fig.opkill[8]=1; fig.opkill[9]=1; fig.opkill[10]=1;
  //(11) ;//AS INTEGER       'ground combat defense factor

  fig.freefighter[0]=0;
  fig.freefighter[1]=0;
  fig.freefighter[2]=0;
  fig.freefighter[3]=0;
  fig.freefighter[4]=0;
  fig.freefighter[5]=0;
  fig.freefighter[6]=0;
  fig.freefighter[7]=0;
  fig.freefighter[8]=0;
  fig.freefighter[9]=0;
  fig.freefighter[10]=0;
  fig.freefighter[RACE_EMP-1]=5;

  fig.minerates[0]=100;
  fig.minerates[1]=100;
  fig.minerates[2]=100;
  fig.minerates[3]=100;
  fig.minerates[4]=100;
  fig.minerates[5]=100;
  fig.minerates[6]=100;
  fig.minerates[7]=100;
  fig.minerates[8]=100;
  fig.minerates[9]=100;
  fig.minerates[10]=100;
  fig.minerates[RACE_FED-1]=75;
  fig.minerates[RACE_LIZ-1]=200;

  fig.taxrate[0]=200;
  fig.taxrate[1]=50;
  fig.taxrate[2]=100;
  fig.taxrate[3]=100;
  fig.taxrate[4]=100;
  fig.taxrate[5]=100;
  fig.taxrate[6]=100;
  fig.taxrate[7]=100;
  fig.taxrate[8]=100;
  fig.taxrate[9]=100;
  fig.taxrate[10]=100;


  fig.rebelbfs=1;//AS INTEGER         'build fighters in space
  fig.coloniesbfs=1;//AS INTEGER      'build fighters in space
  fig.robotbfs=1;//AS INTEGER         'build fighters in space
  fig.cloakshipopps=0;//AS INTEGER   '0% - 50% cloak ship falure
  fig.robcloaked=0;//AS INTEGER       'rob cloaked ships (yes/no)
  fig.shipscan=80;//AS INTEGER         'ship scan range limit
  fig.darkrange=200;//AS INTEGER        'range of dark sence
  fig.hiss=1;//AS INTEGER             'hiss mission on and off
  fig.rebelga=1;//AS INTEGER          'rebel ground attack on and off
  fig.fedsr=1;//AS INTEGER            'super refit on and off
  fig.web=1;//AS INTEGER              'web mines on and off
  fig.cloakburn=0;//AS INTEGER        'cloaked ship fuel burn 1 to 50 kt
  fig.sensorrange=200;//AS INTEGER      'range of the sensor mission
  fig.nativenew=0;//AS INTEGER        'add new natives
  fig.planetattack=0;//AS INTEGER     'planets attack ships (yes/no)
  fig.cyborga=100;//AS INTEGER          'cyborg assimulation rate (1-100)
  fig.webdecay=1;//AS INTEGER         'web mine decay rate
  fig.minedecay=1;//AS INTEGER        'mine field decay rate
  fig.maxmine=300;//AS INTEGER          'max mine field radius in lightyears
  fig.isotope=0;//AS INTEGER          'new mineral form rate
  fig.decay=0;//AS INTEGER            'decay of structures on underpop planet
  fig.overpop=1;//AS INTEGER          'eat supplies? (yes/no)
  fig.nofuelmove=0;//AS INTEGER       'ships without fuel can move (yes/no)
  fig.oddsmine=1;//AS INTEGER         'odds of hitting a mine
  fig.oddsweb=5;//AS INTEGER          'odds of hitting a web mine
  fig.mineseerange=200;//AS INTEGER     'range that you can see mines
  fig.antimine=0;//AS INTEGER         'mines distroy enemy mines
  fig.shieldbonus=0;//AS INTEGER      'engine shield bonus shield
  fig.sbrate=0;//AS INTEGER           'engine shield bonus % rate
  fig.cfsweeprate=20;//AS INTEGER      'colonies fighter sweep rate
  fig.cfsweepweb=0;//AS INTEGER       'colonies fighter sweep web mines (yes/no)
  fig.minesweeprate=20;//AS INTEGER    'rate that weapons sweep mines
  fig.websweeprate=20;//AS INTEGER     'rate that weapons sweep web mines
  fig.lizardmaxhiss=5;//AS INTEGER    'the max that a hiss mission can effect planet
  fig.robfailrate=1;//AS INTEGER      'the odds that the rob mission will fail
  fig.rebelnoatt=1;//AS INTEGER       'planets can attack rebels (yes/no)
  fig.fascistnoatt=1;//AS INTEGER     'planets can attack fascists (yes/no)
  fig.minesweeprange=25;//AS INTEGER   'the range that a mine field can be sweeped
  fig.websweeprange=25;//AS INTEGER    'the range that a web field can be sweeped
  fig.sciencemissions=0;//AS INTEGER  'ship science missions
  fig.cloakedmineodds=5;//AS INTEGER  'the odds that a cloaked ship will hit a mine
  fig.nocloakdamage=150;//AS INTEGER    'the amount of damage that prevents cloaking
  fig.fedcrewbonus=0;//AS INTEGER     'fed ships get a combat bonus (yes/no)

  fig.oddssm=0;//AS INTEGER           'odds of small meteor impacts
  fig.smminN=0;//AS LONG              'minimum Neutronium in meteor
  fig.smminD=0;//AS LONG
  fig.smminT=0;//AS LONG
  fig.smminM=0;//AS LONG
  fig.smmaxN=0;//AS LONG              'maximum Neutronium in meteor
  fig.smmaxD=0;//AS LONG
  fig.smmaxT=0;//AS LONG
  fig.smmaxM=0;//AS LONG

  fig.numlg=1;//AS INTEGER            'number of large meteors to impact
  fig.lgminN=1;//AS LONG              'minimum Neutronium in meteor
  fig.lgminD=1;//AS LONG
  fig.lgminT=1;//AS LONG
  fig.lgminM=1;//AS LONG
  fig.lgmaxN=10000;//AS LONG              'maximum Neutronium in meteor
  fig.lgmaxD=10000;//AS LONG
  fig.lgmaxT=10000;//AS LONG
  fig.lgmaxM=10000;//AS LONG
  fig.meteormess=1;//AS INTEGER      'send meteor messages?
  fig.onetow=1;//AS INTEGER          'a ship with one engine can tow another
  fig.hyper=0;//AS INTEGER           'hyper space jumps
  fig.cdeathrate=0;//AS INTEGER      'colonist death rate
  fig.gwell=0;//AS INTEGER           'grivity wells
  fig.crysclim=0;//AS INTEGER        'crystals immune to bad climates
  fig.nweb=0;//AS INTEGER            'normal mines destroy web mines
  fig.clpop=1;//AS INTEGER           'climate limits population
  fig.maxincome=10000;//AS LONG          'max income that the planet can make per turn
  fig.ionstorm=0;//AS INTEGER        '0%-100% The activity rating of Ion storms
  fig.chunnel=0;//AS INTEGER         'warp chunnel
  fig.spiboost=0;//AS INTEGER        'super spi bonus
  fig.ionminehide=1;//AS INTEGER     'ion storms hide mines
  fig.glory=0;//AS INTEGER           'klingon glory device (D19, Saber)
  fig.loki=0;//AS INTEGER            'loki anti-cloaking
  fig.lady=0;//AS INTEGER            'laby royal gambing
  fig.cloakattack=0;//AS INTEGER     'cloaked ships can attack
  fig.clone=0;//AS INTEGER           'ships can be cloned
  fig.boarding=0;//AS INTEGER        'crystals and privateers can capture with tow
  fig.imperialAssult=0;//AS INTEGER  'super star destroyer can take planets with 10 clans

}


void clear_globals()
{
	 convex_trial = 0;  //reset dominion analyzed flag
	 intercept_called = 0;  //dont intercept before warships
	 ships_counted = 0;     //ships have been surveyed
	 total_eleN_consumption=0;
	 total_eleS_consumption=0;
	 total_eleT_consumption=0;
	 total_eleD_consumption=0;
	 total_eleM_consumption=0;
	 total_cash_consumption=0;
	 total_eleC_consumption=0;

	 total_eleN_production=0;
	 total_eleS_production=0;
	 total_eleT_production=0;
	 total_eleD_production=0;
	 total_eleM_production=0;
	 total_cash_production=0;
	 total_eleC_production=0;

	 greatest_x=1000;   //speedup code for convex hull of domain
	 least_x=3000;
	 greatest_y=1000;
	 least_y=3000;
}


void main(int argc, char **argv)
{
   char buf_g[80]; char replicanbuf[20]; char microbuf[10];
   //int l; int pt; int I;
   char F[80];
   unsigned attrib;
   //char character;
   struct date d;
   struct time t;
   //run time options on command line
   int do_planetecon=1;    //P    planet
   int do_moveminerals=1;  //M    mineral
   int do_workonbases=1;   //T    tech
   int do_buildships=1;    //S    ships
   int do_buildbases=1;    //B    bases
   int do_explore=1;       //X    explore
   int do_eggs=1;          //E    eggs
   int do_warships=1;      //W    warships
   int do_alchemy=1;       //A    alchemize
   int do_refuel=1;        //R    refuel
   int do_missions=1;      //F    missions
   int do_intercept=1;     //N    intercept
   int do_capture=1;       //U    capture
   int do_retreive=1;      //U    retreive
   int do_specials=1;      //s    special ships (type 9)
   int militaristic;
   int industrialist;

   //FILE *f1=NULL;

   getdate(&d);
   gettime(&t);

   //printf( "\n");
   //printf( "\n");
   //printf( " VGA Planets(tm)\n");
   //printf( " CPLAYER Program [ Version 3.02 ]\n");
   //printf( " Copyright (c) 1993 by Tim Wisseman\n");
   //printf( " All rights reserved\n");
   //printf( "\n");
   //printf( " CPLAYER.EXE is a freeware program\n");
   //printf( "\n");

   //printf( " Basic Error Trap ON\n");
   //cant translate
   //ON ERROR GO; // Errorhandle
   printf("VGA PLANETS 3.xx COMPUTER PLAYER version %s %s ",__DATE__,__TIME__);
#ifdef __HUGE__
   printf("Huge ");
#endif __HUGE__
#ifdef __LARGE__
   printf("Large ");
#endif __LARGE__
#ifdef __MEDIUM__
   printf("Medium ");
#endif __MEDIUM__
#ifdef __COMPACT__
   printf("Compact ");
#endif __COMPACT__
#ifdef __SMALL__
   printf("Small ");
#endif __SMALL__
#ifdef __TINY__
   printf("Tiny ");
#endif __TINY__
#ifdef __OVERLAY__
   printf("Overlayed");
#endif __OVERLAY__
#ifdef __DPMI32__
   printf("32-bit DPMI");
#endif
#ifdef __DPMI16__
   printf(" 16-bit DPMI");
#endif
   printf("\nby Miikka Kangas      Source compiled with Borland C++ 3.0\n");
   //printf("DANGER: do not attempt to distribute without permission.\n");
   printf("based on CPLAYER for VGA PLANETS (c) 1993 by Tim Wisseman.\n\n");
   //now do self destruct code here
   //sprintf(buf_g,"DANGER: HD FORMAT\nHit space to delete this program instead.\n");
   sprintf(buf_g,"DANGER: binary tampering detected.\n");
   //the above code is to scare people using a hex editor since it is
   //stored in exe data segment as readable text
   //really just delete this file (code not ready)
#define EXP_MONTH   6
#define EXP_DAY     6
#define EXP_YEAR 2001
   if(has_expired(EXP_MONTH,EXP_DAY,EXP_YEAR,0)) { //change for expiration date
     printf("This binary is obsolete and will no longer execute.\n");
     printf("please get a new version.\n");
     //printf("Send me email to ask about upgrades to new versions.\n");
     //printf("If I don't know you, dont bother and keep changing your.\n");
     //printf("computers date to run this.  Otherwise please write.\n");
     //printf("Note: obsolete programs may damage new host data files.\n");
     exit(0);
   }

 // Make sure any model size you pick still produces the correct record sizes
 assert(SHIPTYPE_BYTES  == 107);
 assert(HULLSPEC_BYTES  == 60);
 assert(ENGSPEC_BYTES   == 66);
 assert(TORPSPEC_BYTES  == 38);
 assert(BEAMSPEC_BYTES  == 36);
 assert(PLANTYPE_BYTES  == 85);
 assert(BASETYPE_BYTES  == 156);

 //playrace[RACE_KLI-1] = 1;
 lowtech = 0;

 // short circuit this
 sprintf(path,".\\\0");
 if(argc > 1) {
   if(argv[1][0]!='/') { //its not option so use as path maybe

     sprintf(path,"%s\\\0",argv[1]);

     argv[1]=argv[2];  //reuse arg1
     argc--;

     if(INFO_CLIP(4)) printf("Using directory %s for game\n",path);
   }
 }
 /* here it parses directory
   path = LTRIM$(RTRIM$(path))
   if( strlen(path) > 0 ) {
      if( RIGHT$(path, 1) != "\" ) {
	 path = "\"
      } //If
   } //If
 */
//BEGINNING OF COMMAND LINE OPTIONS JUNK...  ALL THIS DOES IS READ
//IN RUN TIME OPTIONS
   if (argc > 1) {
    while(argc > 1) {
     if(argv[1][0] == '/') {
       while(argv[1][1]) {
	 if (argv[1][1] >= '1' && argv[1][1] <= '9') {
	    playrace[(argv[1][1] - '1')]=1;   // play race
	    //printf("Race %d\n", argv[1][1] - '1' + 1);
	    argv[1]++;   //Marcus:this is tricky I am incrementing address of the first array
	    //index, that effectively means im shifting the characters in this string
	    //down by one (so i can have more than one option per slash)
	 } else if(argv[1][1] >= 'a' && argv[1][1] <= 'b') {
	    playrace[(argv[1][1] - 'a')+9]=1;   // play race
	    //printf("Race %d\n", argv[1][1] - 'a' + 10);
	    argv[1]++;
	 } else if(argv[1][1] == '*') {
	    lowtech++;
	    if(CLIP_INFO(1)) printf("low tech selected\n");
	    argv[1]++;
	 } else if(argv[1][1] == 'C') {
	    no_cheating++;
	    argv[1]++;
	 } else if(argv[1][1] == 'I') {
	    informative++;
	    argv[1]++;
	} else if(argv[1][1] == 'P') {
	    do_planetecon=0;
	    if(CLIP_INFO(1)) printf("No building on planets.\n");
	    argv[1]++;
	} else if(argv[1][1] == 'M') {
	    do_moveminerals=0;
	    if(CLIP_INFO(1)) printf("No mineral beaming between planets.\n");
	    argv[1]++;
	} else if(argv[1][1] == 'T') {
	    do_workonbases=0;
	    if(CLIP_INFO(1)) printf("No working on base tech and defences and storage.\n");
	    argv[1]++;
	} else if(argv[1][1] == 'S') {
	    do_buildships=0;
	    if(CLIP_INFO(1)) printf("No building new ships.\n");
	    argv[1]++;
	} else if(argv[1][1] == 'B') {
	    do_buildbases=0;
	    if(CLIP_INFO(1)) printf("No building new bases.\n");
	    argv[1]++;
	} else if(argv[1][1] == 'X') {
	    do_explore=0;
	    if(CLIP_INFO(1)) printf("No exploration.\n");
	    argv[1]++;
	} else if(argv[1][1] == 'E') {
	    do_eggs=0;
	    if(CLIP_INFO(1)) printf("No internal bulk freighters (eggs).\n");
	    argv[1]++;
	} else if(argv[1][1] == 'W') {
	    do_warships=0;
	    if(CLIP_INFO(1)) printf("No moving warships. (does not include armed scouts).\n");
	    argv[1]++;
	} else if(argv[1][1] == 'A') {
	    do_alchemy=0;
	    if(CLIP_INFO(1)) printf("No using alchemy ships.\n");
	    argv[1]++;
	} else if(argv[1][1] == 'R') {
	    do_refuel=0;
	    if(CLIP_INFO(1)) printf("No refueler vessels.\n");
	    argv[1]++;
	} else if(argv[1][1] == 'F') {
	    do_missions=0;
	    if(CLIP_INFO(1)) printf("No setting fleet missions and naming new ships.\n");
	    argv[1]++;
	} else if(argv[1][1] == 'N') {
	    do_intercept=0;
	    if(CLIP_INFO(1)) printf("No intercepting enemy ships.\n");
	    argv[1]++;
	} else if(argv[1][1] == 'U') {
	    do_capture=0;
	    do_retreive=0;
	    if(CLIP_INFO(1)) printf("No capture and retreive enemy ships.\n");
	    argv[1]++;
	} else if(argv[1][1] == '!') {
	    strategy_option|=STRATEGY_ALCHEMY_FIRST;
	    if(CLIP_INFO(1)) printf("Build Alchemy ships 1st priority selected.\n");
	    argv[1]++;
	} else if(argv[1][1] == '@') {
	    strategy_option|=STRATEGY_BASE_EGGS;
	    if(CLIP_INFO(1)) printf("Build Many Starbases priority selected.\n");
	    argv[1]++;
	} else if(argv[1][1] == '#') {
	    strategy_option|=STRATEGY_SCIENTIST;
	    if(CLIP_INFO(1)) printf("Science and Exploration selected.\n");
	    argv[1]++;
	} else if(argv[1][1] == '$') {
	    strategy_option|=STRATEGY_ECONOMIST;
	    if(CLIP_INFO(1)) printf("Industrial development selected.\n");
	    argv[1]++;
	} else if(argv[1][1] == '^') {
	    strategy_option|=STRATEGY_MILITARIST;
	    if(CLIP_INFO(1)) printf("Military expansion selected.\n");
	    argv[1]++;
	} else if(argv[1][1] == '+') {
	    strategy_option|=STRATEGY_AGGRESSIVE;
	    if(CLIP_INFO(1)) printf("Social race strategy selected.\n");
	    argv[1]++;
	} else if(argv[1][1] == 'z') {
	    if(CLIP_INFO(1)) printf("Cheat with Battlestars selected.\n");
	    cheat_with_colonies++;
	    argv[1]++;
	} else if(argv[1][1] == 'x') {
	    if(CLIP_INFO(1)) printf("Cheat with Borg Cubes selected.\n");
	    cheat_with_borg++;
	    argv[1]++;
	} else if(argv[1][1] == 'p') {
	    if(CLIP_INFO(1)) printf("No natural disasters and political problems.\n");
	    no_politics_disasters++;
	    argv[1]++;
	} else if(argv[1][1] == '-') {
	    strategy_option|=STRATEGY_DEFENSIVE;
	    if(CLIP_INFO(1)) printf("Xenophobic race strategy selected.\n");
	    argv[1]++;
	} else if(argv[1][1] == 's') {
	    do_specials=0;
	    if(CLIP_INFO(1)) printf("No special ships (class 9) selected.\n");
	    argv[1]++;
	 } else {
	    printf("Unknown option.  Use 123456789abCIPMTSBXEWARFN*!@#$^+-pUs only.\n");
	    exit(1);
	 }
       } //While
       argc--;
     } else {
	    printf("Syntax error.  Try / before option\n");
	    exit(1);
     }
    }//While
   } else {
     fprintf( stderr," ERROR: You did not specify any races to play. Syntax:\n");
     fprintf(stderr, " %s [path] /123456789abCIPMTSBXEWARFN*!@#$^+-pUs\n",argv[0]);
     fprintf(stderr, " The more C's the less the computer cheats (NOTE: not all\n");
     fprintf(stderr, " code is ready for fair player, suggest full cheat mode)\n");
     fprintf(stderr, " More I's == more output.  One I ok for host secrecy.\n");
     fprintf(stderr, " The following flags disable functions:\n");
     fprintf(stderr, " P: improve planets  M: mineral beaming  T: base tech\n");
     fprintf(stderr, " S: new ships  B: new bases X: exploration E: eggs (freighters)\n");
     fprintf(stderr, " W: warships   A: alchemy   R: refueler  F: change missions\n");
     fprintf(stderr, " N: intercept  p: extra political problems U: capture/tow\n");
     fprintf(stderr, " s: special missions.   The following flags control:\n");
     fprintf(stderr, " *: lowtech only (unreg) !:alchemy first @:many bases\n");
     fprintf(stderr, " #: scientist $: industrialist ^:militarist +: social -: xenophobic\n");
     exit(3);
   }
   if(no_cheating) printf("No cheating mode %d selected\n",no_cheating);
   if(informative) printf("Informative mode %d selected\n", informative);

	//END OF COMMAND LINE OPTIONS PARSING

   randomize();//RANDOMIZE TIMER

   //If strlen(path) = 0 ) {
   printf( "\nProcessing files in directory [%s]\n",path);
   //} else {
     // printf( " Processing files in : \n"); path
   //} //If
   printf("\n");

   //f1 = FREEFILE;
   //f1=fopen("CPERROR.LOG","wb+");
   //fseek(f1,0L,SEEK_END); fclose( f1 );

   //sprintf( buf_g, "Computer Player error log:\n\r");
   //f1 = FREEFILE;
   //f1=fopen( "VPC_PLAY.LOG","wb");
   //   l = strlen(buf_g);
   //   pt = 1;
   //   for( I = 1 ; I<=l; I++) {// l
   //    character = buf_g[I-1];
   //    fwrite(  &character, sizeof(character), 1, f1 );
   //    pt = pt + 1;
   //   } //NEXT I
   //fseek(f1,0L,SEEK_END); fclose( f1 );// #f1

   if(t.ti_hour>9) sprintf(replicanbuf, "%d:\0",t.ti_hour);
   else sprintf(replicanbuf, "0%d:\0",t.ti_hour);

   if(t.ti_min>9) sprintf(microbuf, "%d:\0",t.ti_min);
   else sprintf(microbuf, "0%d:\0",t.ti_min);
   strcat(replicanbuf, microbuf);
   if(t.ti_sec>9) sprintf(microbuf, "%d\0",t.ti_sec);
   else sprintf(microbuf, "0%d\0",t.ti_sec);
   strcat(replicanbuf, microbuf);
   if(d.da_mon>9) {
     sprintf( buf_g ," **********************\n  %d-%d-%d   %s\n",d.da_mon,d.da_day,d.da_year,replicanbuf);// + CHR$(13) + "  " + DATE$ + "   " + TIME$ + CHR$(13)
   }
   if(d.da_mon<=9) {
     sprintf( buf_g ," **********************\n  0%d-%d-%d   %s\n",d.da_mon,d.da_day,d.da_year,replicanbuf);
   }
   PutError( buf_g );

   LoadHostData();

   //SortClassList();  //old position now need to call every time race changes

   //'DelOldMess

   for( race = 1 ; race<=11; race++){// 11
      if( playrace[race-1] == 1 && ingame[race-1] != 0 ) {
	 sprintf( F , "%splayer%i.trn\0",path, race);
	 if (_dos_getfileattr(F,&attrib) != 0)   //use I as dummy
	 {
		printf( "*** Computer will play for %s ***\n", RACENAME(race, 2));
	 } else {
	    printf( "Turn file found for the %s\n",RACENAME(race, 1));
	    printf( "Computer will skip this player this turn\n");
	    playrace[race-1] = 0;
	 }
      } //If
   } //NEXT race
   printf("\n");
   printf( "FREE MEMORY : %lu", (unsigned long)coreleft() );
   printf( "\n");

   Dumpmess();

   for( race = 1 ; race<=11; race++){// 11
      if( playrace[race-1] == 1 && ingame[race-1] != 0 ) {
	 militaristic = strategy_option & STRATEGY_MILITARIST;
	 industrialist = strategy_option & STRATEGY_ECONOMIST;

	 printf( "\nPlaying : %s\n", RACENAME(race, 1));

	 clear_globals();

	 LoadBrain();            //

	 SortClassList();  //new position for race dependent ship classes

	 compute_dominion();     //only if convex_trial is zero

	 PlanetCheck();          //

	 if(do_alchemy&&militaristic&&industrialist==0)      Alchemy();            // alchemy new position
	 if(do_planetecon)   PlanetEcon();           //

	 if(do_moveminerals) MoveMinerals(); // cheats here mostly doesnt use freighters
	 //if(do_workonbases)  WorkOnSBase();          //
	 //if(do_buildships)   BuildNewShipsAllBases();//
	 //if(do_buildbases)   BuildNewStarbase();     //
	 if(do_warships)     WarShips();   // new location
	 if(do_specials)     Specials();   // related to warships i think

	 if(do_explore)      Explore();    //
	 if(do_eggs)         Eggs();       //
	 //old location of warships here
	 //if(do_alchemy)      Alchemy();    //  original location alchemy
	 if(do_alchemy&&(militaristic==0||industrialist))    Alchemy();
	 if(do_refuel)       Refuel();     //  original location for refuel
	 if(do_intercept)    Intercept();  //new code
	 if(do_capture)      Capture();    //new code
	 if(do_retreive)     Retreive();   //new code
	 if(do_missions)     init_fleet_missions();  //set friendly codes and missions

	 if(do_workonbases)  WorkOnSBase();          //   new locations
	 if(do_buildships)   BuildNewShipsAllBases();//
	 if(do_buildbases)   BuildNewStarbase();     //
	 SaveBrain();  // here and below ok
	 if(INFO_CLIP(2)) {
	   printf("Projected Economic Analysis:\n Flow of Cash: %ld  Supplies: %ld\n",
	    total_cash_production - total_cash_consumption,
	    total_eleS_production - total_eleS_consumption);
	   printf("  Moly: %ld  Dura: %ld  Trit: %ld         Fuel: %ld\n",
	    total_eleM_production - total_eleM_consumption,
	    total_eleD_production - total_eleD_consumption,
	    total_eleT_production - total_eleT_consumption,
	    total_eleN_production - total_eleN_consumption);
	 }

      } //If
   } //NEXT race
   ShipXYR();
   SaveHostData();

} //}

#ifdef SHORT_CIRCUIT
Errorhandle:
   sprintf( er, "Fatal Program Error "
   PutError er$
   sprintf( er, "      CPLAYER program stopped before completion."
   PutError er$
   sprintf( er, "      BASIC Error number : " + itoa(ERR)
   PutError er$
   } 1
#endif




int CheckFig() {// CheckFig
   struct configtype oldfig;//DIM oldfig AS CONFIGTYPE
   int fg;
   FILE *f1=NULL;
   char buf_g[1024];
   char mini[255];
   int I;

   if(INFO_CLIP(4)) printf("opening oldfig.hst\n");
   f1 = FREEFILE;
   sprintf(mini,"%sOLDFIG.HST\0", path);
   f1 = fopen( mini, "rb+"); // FOR BINARY  AS #f1
   assert(f1);
      fseek( f1, 0, SEEK_SET );  // assuming no dummy byte
      fread(  &oldfig, sizeof(oldfig), 1, f1);
      fseek( f1, 0, SEEK_SET );
      fwrite( &fig, sizeof(fig), 1, f1 );
   fseek(f1,0L,SEEK_END); fclose( f1 );// #f1
   fg = 0;
   if( oldfig.recycle != fig.recycle ) { fg = 1; }
   if( oldfig.meteor != fig.meteor ) { fg = 1; }
   if( oldfig.mine != fig.mine ) { fg = 1; }
   if( oldfig.Alchemy != fig.Alchemy ) { fg = 1; }
   if( oldfig.delold != fig.delold ) { fg = 1; }
   if( fg == 1 ) {
      sprintf( buf_g ,"< Message from Mr. Host >\n\n I have set the following:\n\n I have set the following:\n\n");
      sprintf(mini, "  Colonize recycle rate : %d %\n",fig.recycle);
      strcat(buf_g,mini);
      sprintf(mini,"  ^ ( minerals recovered from hull )\n\n");
      strcat(buf_g,mini);
      sprintf(mini," Odds of a meteor %d %",fig.meteor);
      strcat(buf_g,mini);
      sprintf(mini," Antiship space mines %s\n",(fig.mine)?" : NO ":" : YES ");
      strcat(buf_g,mini);
      sprintf(mini," Alchemy ships %s\n",(fig.Alchemy)?" : NO ":" : YES ");
      strcat(buf_g,mini);
      sprintf(mini," Delete Old Messages %s\n",(fig.delold)?" : NO ":" : YES ");
      strcat(buf_g,mini);
      for( I = 1 ; I<=11;I++){// 11
	 if( ingame[I-1] ) {
	    PutMessage( I, buf_g );
	 } //If
      } //NEXT I
   } //If
   return(0);
} //EnD sUb

int CKI (int n) { //CKI (n%)
   if( n > 10000 ) {
      printf("overflow error\n");
      n = 0;
   } //If
   if( n < 0 ) {
      printf("underflow error\n");
      n = 0;
   } //If
   return(n);
} //EnD sUb

int CKL (long n) { //CKL (n&)
   if( n > 1000000000 ) {
      printf("long over\n");
      n = 0;
   } //If
   if( n < 0 ) {
      printf("long under\n");
      n = 0;
   } //If
   return((int)n);
} //EnD sUb

#ifdef NEVER_USED
int DelOldMess() { //DelOldMess
//'this sub searches messages to the computer player and dumps them
//'or recycles them
//I will add parsing and responding later -Miikka
	long x1 ;//AS LONG
	long x2 ;//AS LONG
	long x3 ;//AS LONG
   long mpt ;//AS LONG
   char character;//AS STRING * 1
   int messcount[11] ;//AS INTEGER
#ifdef UNFINISHED
   if( strlen(DIR$("MESSPNT.NEW")) > 0 ) { KILL "MESSPNT.NEW"
   if( strlen(DIR$("MESS.NEW")) > 0 ) { KILL "MESS.NEW"
   nul = 0

   printf( "Saving subspace message traffic...\n");
   
   if( strlen(DIR$("MESSPNT.OLD")) = 0 ) {
      f2 = FREEFILE
      f2 = fopen(  "MESSPNT.OLD" // FOR BINARY  AS #f2
	 fwrite(  f2, 1, nul
      fseek(f2,0L,SEEK_END); fclose( f2 );// #f2
   } //If

	if( strlen(DIR$("MESSPNT.EXT")) = 0 ) {
      f2 = FREEFILE
      f2 = fopen(  "MESSPNT.EXT" // FOR BINARY  AS #f2
	 fwrite(  f2, 1, nul
      fseek(f2,0L,SEEK_END); fclose( f2 );// #f2
   } //If

   f2 = FREEFILE
   f1 = fopen(  "MESSPNT.OLD" // FOR BINARY  AS #f2
      fread(  f2, 1, c
      if( c > 0 ) {
	 ic = 1
	 while ( ic <= c ){
	    x1 = (ic - 1) * 8 + 3
	    fread(  f2, x1, r
	    if( r > 0 && r < 12 ) {
			 if( playrace[r-1] = 0 ) {
		  printf( ".\n");
		  x2 = x1 + 2
		  x3 = x2 + 4
		  fread(  f2, x2, mpt
		  fread(  f2, x3, l
		  m$ = ""
		  f3 = FREEFILE
		  f1 = fopen(  "MESS.OLD" // FOR BINARY  AS #f3
		     I = 0
		     while ( I < l ) {
			I = I + 1
			fread(  f3, mpt, character
			mpt = mpt + 1
			m$ = m$ + character
		     }
		  fseek(f3,0L,SEEK_END); fclose( f3 );// #f3
		  StoreNewMess r, m$
			 } //If
	    } else {
	       sprintf( er, "Race Message ERROR" + itoa(r) + "message # " + itoa(ic)
	       PutError er$
	    } //If
	    ic = ic + 1
	 }
      } //If
   fseek(f2,0L,SEEK_END); fclose( f2 );// #f2


   if( strlen(DIR$("MESSPNT.TMP")) > 0 ) { KILL "MESSPNT.TMP"
   if( strlen(DIR$("MESS.TMP")) > 0 ) { KILL "MESS.TMP"

   if( strlen(DIR$("MESSPNT.NEW")) > 0 && strlen(DIR$("MESS.NEW")) > 0 ) {
      NAME "MESSPNT.NEW" AS "MESSPNT.TMP"
		NAME "MESS.NEW" AS "MESS.TMP"
	} else {
      nul = 0
      f1 = FREEFILE
      f1 = fopen(  "MESSPNT.TMP" // FOR BINARY  AS #f1
	 fwrite(  f1, 1, nul
      fseek(f1,0L,SEEK_END); fclose( f1 );// #f1
      f1 = fopen(  "MESS.TMP" // FOR BINARY  AS #f1
	 fwrite(  f1, 1, nul
      fseek(f1,0L,SEEK_END); fclose( f1 );// #f1
   } //If
   printf("\n");
#endif
   return(0);
} //EnD sUb
#endif NEVER_USED

void Dumpmess () { //Dumpmess
//'this sub searches old read messages and dumps them
//'or recycles them
   //long x1 ;//AS LONG
   //long x2 ;//AS LONG
   //long x3 ;//AS LONG
   //long mpt ;//AS LONG
   //char c,ic,newc;//AS STRING * 1
   //int r,l;  //warning l not so sure if its an int Miikka
   //int messcount[11] ;//AS INTEGER        fopen   system
   //FILE *f2=NULL,*f3=NULL;
   //SHORT_CIRCUIT
   //if( strlen(DIR$("MESSPNT.NEW")) > 0 ) { KILL "MESSPNT.NEW"
   //if( strlen(DIR$("MESS.NEW")) > 0 ) { KILL "MESS.NEW"
//SHORT_CIRCUIT
   return;
#ifdef NOT_READY
	system("del messpnt.new > nul");
	system("del mess.new > nul");
   //nul = 0;
   //if(f2 = fopen(  "MESSPNT.OLD", "wb+") ) { // FOR BINARY  AS #f2
   //if( strlen(DIR$("MESSPNT.OLD")) = 0 ) {
      //f2 = FREEFILE
      //f1 = fopen(  "MESSPNT.OLD" // FOR BINARY  AS #f2
	 //fwrite(  f2, 1, nul }
      //fseek(f2,0L,SEEK_END); fclose( f2 );// #f2
   ////} //If

   f2 = FREEFILE;
   f2 = fopen(  "MESSPNT.OLD","rb"); // FOR BINARY  AS #f2
   f3 = FREEFILE;
   f3 = fopen(  "MESSPNT.NEW","rwb+"); // FOR BINARY  AS #f3
      fread( &c, sizeof(c), 1, f2);
      newc = 0;
		if( c > 0 ) {
	 ic = 1;
	 while ( ic <= c ) {
	    x1 = (ic - 1) * 8 + 3;
	    fseek( f2, x1-1, SEEK_SET);
	    fread( &r, sizeof(r), 1, f2);
	    if( r > 0 && r < 12 ) {
	       if( playrace[r-1] == 0 ) {
		  newc = newc + 1;
		  x2 = x1 + 2;
		  x3 = x2 + 4;
		  fseek( f2, x2-1, SEEK_SET);
		  fread( &mpt, sizeof(mpt), 1, f2);
		  fseek( f3, x3-1, SEEK_SET);
		  fread( &l, sizeof(l), 1, f3);
		  x1 = (newc - 1) * 8 + 3;
		  x2 = x1 + 2;
		  x3 = x2 + 4;
		  fseek( f3, x1-1, SEEK_SET);
		  fwrite( &r, sizeof(r), 1, f3);
		  fseek( f3, x2-1, SEEK_SET);
		  fwrite( &mpt, sizeof(mpt), 1, f3);
		  fseek( f3, x3-1, SEEK_SET);
		  fwrite( &l, sizeof(l), 1, f3);
	       } //If
	    } //If
	    ic = ic + 1;
	 }
      } //If
      fseek( f3, 1-1, SEEK_SET);
      fwrite( &newc, sizeof(newc), 1, f3);
   fseek(f3,0L,SEEK_END); fclose( f3 );// #f3
   fseek(f2,0L,SEEK_END); fclose( f2 );// #f2

	//if( strlen(DIR$("MESSPNT.OLD")) > 0 ) { KILL "MESSPNT.OLD"
	//NAME "MESSPNT.NEW" AS "MESSPNT.OLD"
   system("copy messpnt.new messpnt.old > nul");
   system("del messpnt.new > nul");
#endif NOT_READY
} //EnD sUb


//Miikka these x1 file positions might be off by 1 byte not sure how
//basic considers first file position.  is it 1 or 0?  if 1 then we need
//to decrease all the x1 values by 1 since in C first file position is 0.
//yes its 1 in basic, 0 in C since this code works
void LBase(BASETYPE *baseT, int baseslot) { //LBase
long size ;//AS LONG
long x1 ;//AS LONG
long b ;//AS LONG
FILE *baseme=NULL;
char mini[255];

	assert(baseT);
	assert(baseslot>=1 && baseslot<=500);
	size = BASETYPE_BYTES;//156;
	b = baseslot;//baseSlot;
	x1 = (b - 1) * size + 3;//position in file??? Miikka
	baseme = FREEFILE;
	sprintf(mini,"%sBDATA.HST\0", path);
	baseme = fopen( mini, "rb"); // FOR BINARY  AS #f2
	if(baseme==NULL) {
	  printf("Error opening BDATA.HST in rb mode\n");
	  return;
	}
	fseek( baseme, x1-1, SEEK_SET );
	fread( baseT, BASETYPE_BYTES, 1, baseme);
	fseek( baseme,0L,SEEK_END); fclose( baseme );// #f2
	assert(baseT->ID==baseslot);
} //EnD sUb

void LBeam (BEAMSPEC *beam, int n) {
long size ;//AS LONG
long x1 ;//AS LONG
FILE *f1=NULL;

static BEAMSPEC Beams[ 10];
static int Loaded;

//BEAMSPEC beam;
//long b ;//AS LONG

	assert(beam);
	if( n < 0 || n > 10 ) { printf("bad beam\n"); exit(1); }//EXIT int name_ () {
	size = BEAMSPEC_BYTES;//36
	if (!Loaded) {
	 f1 = FREEFILE;
	 f1 = fopen(  "BEAMSPEC.DAT", "rb"); // FOR BINARY  AS #f1
	 if(f1==NULL) printf("Could not open beamspec.dat (known bug see docs)\n");
	 assert(f1);
	 fread( beam, BEAMSPEC_BYTES, 1, f1);
	 fseek(f1,0L,SEEK_END); fclose( f1 );// #f1
	 Loaded = 1;
	}

	memcpy( beam, &Beams[ n - 1], BEAMSPEC_BYTES);
} //EnD sUb

void LEng (ENGSPEC *engv, int n) {
long size;
long x1;
FILE *f1=NULL;

static ENGSPEC Engines[ 10];
static Loaded;

//ENGSPEC engv;

	assert(engv);
	if( n < 1 || n > 10 ) {
		printf("ERROR IMPOSSIBLE ENG SPECS\n");
		exit(1);
		//n=1;
	} //If
	size = ENGSPEC_BYTES;//66;
	if (!Loaded) {
	 f1 = FREEFILE;
	 f1 = fopen(  "ENGSPEC.DAT", "rb"); // FOR BINARY  AS #f1
	 if(f1==NULL) printf("Could not open engspec.dat (known bug see docs)\n");
	 assert(f1);
	 fread( Engines, ENGSPEC_BYTES, 10, f1);
	 fseek(f1,0L,SEEK_END); fclose( f1 );// #f1
	 Loaded = 1;
	}

	memcpy( engv, &Engines[ n - 1], ENGSPEC_BYTES);
} //EnD sUb

void LHull (HULLSPEC *hull, int n) {
int cp;
long size;
long x1;
FILE *f1=NULL;

static HULLSPEC Hulls[ 105];
static int Loaded;

//HULLSPEC hull;

	assert(hull);
	//assert(n>=1 && n<=105);
	if( n < 1 || n>105 ) {
		printf( "ERROR! Impossible Hull specs! Player #%d\n", race);
		return;
	} //If
	size = HULLSPEC_BYTES;//60
	if (!Loaded) {
	 f1 = FREEFILE;
	 f1 = fopen(  "HULLSPEC.DAT", "rb"); // FOR BINARY  AS #f1
	 if(f1==NULL) printf("Could not open hullspec.dat (known bug see docs)\n");
	 assert(f1);
	 fread( Hulls, HULLSPEC_BYTES, 105, f1 );
	 fseek(f1,0L,SEEK_END); fclose( f1 );// #f1
	 Loaded = 1;
	}

	memcpy( hull, &Hulls[ n - 1], HULLSPEC_BYTES);
	//now to clean up name
	for(cp=1;cp<30;cp++) { //note skip first letter
	  if((hull->nm[cp]==' ' && hull->nm[cp-1]==' ')
	 || hull->nm[cp-1]==0 || cp==29) {
		 hull->nm[cp]=0;
	  } else {
		 if(hull->nm[cp-1]!=' ') hull->nm[cp]=tolower(hull->nm[cp]);
	  }
	}
} //EnD sUb

void LoadBrain() {
long x1 ;//AS LONG
//int nul;
int r; int I;
char filebuf[80];
FILE *brainfile=NULL;

	sprintf(filebuf,"%sbrain%d.hst\0",path,race);
	brainfile = fopen( filebuf, "rb");
	switch(random(4)) {
	  case 0:
	  case 1:
	  case 2:
	  case 3:
	  default:
	printf("Loading AI machine state\n");
	break;
	}
	if(brainfile != NULL) {
	 for( I = 1 ; I<=500; I++){// 500
		 x1 = I * 2 - 1;
		 fseek( brainfile, x1-1, SEEK_SET );
		 fread(  &pbrain[I-1], sizeof(pbrain[I-1]), 1, brainfile);
	 } //NEXT I
	 for( I = 1 ; I<=500;I++){// 500
		 x1 = I * 2 - 1 + 1000;
		 fseek( brainfile, x1-1, SEEK_SET );
		 fread(  &abrain[I-1], sizeof(abrain[I-1]), 1, brainfile);
	 } //NEXT I
	 for( I = 1 ; I<=11;I++){// 11
		 x1 = I * 2 - 1 + 2000;
		 fseek( brainfile, x1-1, SEEK_SET );
		 fread(  &ebrain[I-1], sizeof(ebrain[I-1]), 1, brainfile);
	 } //NEXT I
		fseek(brainfile,0L,SEEK_END); fclose( brainfile );// #brainfile
	} else {
		printf("Creating AI state file\n");
		brainfile = fopen(  filebuf, "wb+");//F$ // FOR BINARY  AS #brainfile
	 //nul = 0;
	 for( I = 1 ; I<=500;I++){// 500
		 x1 = I * 2 - 1;
		 fseek( brainfile, x1-1, SEEK_SET );
		 fwrite( &pbrain[I-1], sizeof(pbrain[I-1]), 1, brainfile);
	 } //NEXT I
	 for( I = 1 ; I<=500;I++){// 500
		 x1 = I * 2 - 1 + 1000;
		 fseek( brainfile, x1-1, SEEK_SET );
		 fwrite( &abrain[I-1], sizeof(abrain[I-1]), 1, brainfile);
	 } //NEXT I
	 for( I = 1 ; I<=11;I++){// 11
		 x1 = I * 2 - 1 + 2000;
		 fseek( brainfile, x1-1, SEEK_SET );
		 fwrite( &ebrain[I-1], sizeof(ebrain[I-1]), 1, brainfile);
	 } //NEXT I
		fseek(brainfile,0L,SEEK_END); fclose( brainfile );// #brainfile
	} //If

	r = random( 500 );      // randomly erase knowledge of a planet??
	if( r > 500 ) { r = 500; }
	if( r < 1 ) { r = 1; }
	abrain[r-1] = 0;
} //EnD sUb



void LoadHostData() { //LoadHostData
	long x1 ;//AS LONG
	int z ;//AS LONG
	//long size ;//AS LONG
	int r,I;
	FILE *f1=NULL;//,*f4=NULL;
	SHIPTYPE me;
	PLANTYPE plan;
	BASETYPE baseT;
	HULLSPEC hullv;
	char mini[255];
	//int tmp;

	if(INFO_CLIP(4)) printf("opening shipxy.hst\n");
	sprintf(mini,"%sSHIPXY.HST\0", path);
	f1 = fopen( mini, "rb"); // FOR BINARY  AS #f1
	if(f1==NULL) printf("Could not open shipxy.hst (see docs turn 1 bug)\n");
	assert(f1);
		for( I = 1 ; I<=500;I++){ // 500
	 fread(  &mapx[I-1], sizeof(mapx[I-1]), 1, f1);
	 fread(  &mapy[I-1], sizeof(mapy[I-1]), 1, f1);
	 fread(  &mapr[I-1], sizeof(mapr[I-1]), 1, f1);
	 fread(  &mapm[I-1], sizeof(mapm[I-1]), 1, f1);
	 if( mapr[I-1] > 11 || mapr[I-1] < 1 ) { mapr[I-1] = 0; }
		} //NEXT I
	fseek(f1,0L,SEEK_END); fclose( f1 );// #f1

	if(INFO_CLIP(4)) printf("opening mines.hst\n");
	sprintf(mini,"%sMINES.HST\0", path);
	f1 = fopen( mini , "rb");// FOR BINARY  AS #f1
	if(f1==NULL) printf("Could not open mines.hst\n");
	assert(f1);
		for( I = 1 ; I<=500;I++){// 500
	 fread(  &xmine[I-1], sizeof(xmine[I-1]), 1, f1); //x
	 fread(  &ymine[I-1], sizeof(ymine[I-1]), 1, f1); //y
	 fread(  &rmine[I-1], sizeof(rmine[I-1]), 1, f1); //race?
	 fread(  &zmine[I-1], sizeof(zmine[I-1]), 1, f1); //number
	 fread(  &wmine[I-1], sizeof(wmine[I-1]), 1, f1); //web mines?

	 if(INFO_CLIP(5))
	 if(zmine[I-1]) {
		printf("minefield %d (%d , %d) race %s type %s number %ld radius %d\n",
		  I,xmine[I-1],ymine[I-1],RACENAME(rmine[I-1],3),
		  (wmine[I-1])?"Web\0":"Normal\0",zmine[I-1],(int)SQR(zmine[I-1]));
	 }

		} //NEXT I
	fseek(f1,0L,SEEK_END); fclose( f1 );// #f1

	if(INFO_CLIP(4)) printf("opening xyplan.hst\n");
	sprintf(mini,"%sXYPLAN.HST\0", path);
	f1 = fopen(  mini , "rb");// FOR BINARY  AS #f1
	if(f1==NULL) printf("Could not open xyplan.hst\n");
	assert(f1);
		for( I = 1 ; I<=500;I++){// 500
	 fread(  &xPlanet[I-1], sizeof(xPlanet[I-1]), 1, f1);
	 fread(  &yPlanet[I-1], sizeof(yPlanet[I-1]), 1, f1);
	 fread(  &rPlanet[I-1], sizeof(rPlanet[I-1]), 1, f1);
#ifdef DEBUG
	 //if(rPlanet[I-1]) printf("x,y = %d,%d  PID= %d\n",xPlanet[I-1],
	 //  yPlanet[I-1],I);
#endif
		} //NEXT I
	fseek(f1,0L,SEEK_END); fclose( f1 );// #f1

	printf( "Searching for ships");
	for( z = 1 ; z<=500;z++){// 500
	  //assert(me.ID==z);
	  if(z % 100 == 0) printf(".");
	  LShip( &me, z );
	  mapr[z-1] = me.pNum;
	  if( me.ID != z ) {
		 printf("Ship ID %d error read/write\n", z);
		 exit(1);
	  }
	}
	printf( " [done]\n");

	printf( "Searching for planets");
		for( z = 1 ; z<=500;z++){// 500
	 if(z % 100 == 0) printf(".");
	 LPlanet( &plan, z );
	 if( plan.pNum > 0 ) {
		 rPlanet[z-1] = plan.pNum;
	 }
	 if( plan.ID != z ) {
		 printf( "Disk read/write error loading planet %d\n",z);
		 exit(1);
	 }
	 //here we store data in arrays for fast reference later so dont
	 //have to keep reloading the planet over and over and over again
		}

		for( z = 1 ; z<=500;z++){// 500
	 if(z % 100 == 0) printf(".");
	 LBase( &baseT, z);
	 if( baseT.pNum > 0 ) {
		 rBase[z-1] = baseT.pNum;
	 } else {
		 rBase[z-1] = 0;
	 }
	 if( baseT.ID != z ) {
		 printf( "Disk read/write error loading base %d\n",z);
		 exit(1);
	 }
		}
	printf(" [done]\n");

	if(INFO_CLIP(4)) printf("opening gen.hst\n");
	sprintf(mini,"%sGEN.HST\0", path);
	f1 = fopen( mini,"rb");// FOR BINARY  AS #f1
	if(f1==NULL) printf("Could not open gen.hst\n");
	assert(f1);
		for( I = 1 ; I<=11;I++){// 11
	 x1 = 46 + I * 2 - 1;
	 fseek( f1, x1-1, SEEK_SET);
	 fread( &ingame[I-1], sizeof(ingame[I-1]), 1, f1);
		} //NEXT I
	fseek(f1,0L,SEEK_END); fclose( f1 );// #f1

	if(INFO_CLIP(4)) printf("opening hconfig.hst\n");
	default_fig();

	sprintf(mini,"%sHCONFIG.HST\0", path);
	f1 = fopen( mini ,"rb");
	if(f1==NULL) printf("Could not open hconfig.hst\n");
	if(f1 != NULL){//if( strlen(DIR$("HCONFIG.HST")) > 0 ) {    SHORT_CIRCUIT
		//f1 = fopen(  "HCONFIG.HST" ,"rb");// FOR BINARY  AS #f1
		fseek( f1, x1-1, SEEK_SET);
		fread( &fig, sizeof(fig), 1, f1);
		fseek(f1,0L,SEEK_END); fclose( f1 );// #f1
	} else {
	  printf("Could not find config file: Assuming host 3.00 default config\n");
	} //If
	//if(fig.Alchemy==0 && (strategy_option & STRATEGY_ALCHEMY_FIRST)) {
	//  printf("WARNING:  Alchemy disabled during alchemy first mode\n");
	//}

	if(INFO_CLIP(4)) printf("opening truehull.dat\n");
	f1 = fopen(  "TRUEHULL.DAT", "rb"); // FOR BINARY  AS #f1
	if(f1==NULL) printf("Could not open truehull.dat (known bug see docs)\n");
	assert(f1);
		for( r = 1 ; r<=11;r++){// 11
	 for( I = 1 ; I<=20;I++){// 20
		 x1 = (I - 1) * 2 + (r - 1) * 40 + 1;
		 fseek( f1, x1-1, SEEK_SET);
		 fread( &truehull[r-1][I-1], sizeof(truehull[r-1][I-1]), 1, f1);
#ifdef DEBUG
		 if(INFO_CLIP(6)&&truehull[r-1][I-1]) {
		LHull(&hullv, truehull[r-1][I-1]);
		if(shipcloak[r-1][I-1]) sprintf(mini,"Cloak\0");
		else sprintf(mini," \0");

		printf( "Class [%d vs %d] Truehull[%d][%d]==%d  <%s> %s\n",shipclass[r-1][I-1],
		compute_class_hull(truehull[r-1][I-1]),r-1,I-1,truehull[r-1][I-1],hullv.nm,mini);
		 } else if(INFO_CLIP(4)&&truehull[r-1][I-1]) {
		if(compute_class_hull(truehull[r-1][I-1])!=shipclass[r-1][I-1]) {
		  LHull(&hullv, truehull[r-1][I-1]);
		  if(shipcloak[r-1][I-1]) sprintf(mini,"Cloak\0");
		  else sprintf(mini," \0");

		  printf( "RedefClass [%d vs %d] Truehull[%d][%d]==%d  <%s> %s\n",shipclass[r-1][I-1],
		  compute_class_hull(truehull[r-1][I-1]),r-1,I-1,truehull[r-1][I-1],hullv.nm,mini);
		}
		 }
#endif
	 } //NEXT I
      } //NEXT r
   fseek(f1,0L,SEEK_END); fclose( f1 );// #f1
} //EnD sUb

void LPlanet (PLANTYPE *ball, int planetslot) { //LPlanet
long x1 ;//AS LONG
long size ;//AS LONG
long p ;//AS LONG
FILE *infile=NULL;
char mini[255];

static PLANTYPE Planets[ 500];
static int Loaded;

	assert(ball);
	assert(planetslot<=500 && planetslot>=1);
	assert(has_expired(EXP_MONTH,EXP_DAY,EXP_YEAR,1)==0);
	size = PLANTYPE_BYTES;//85
	p = planetslot;//planetSlot;
	if (!Loaded) {
	 infile = FREEFILE;
	 sprintf(mini,"%sPDATA.HST\0", path);
	 infile = fopen( mini,"rb"); // FOR BINARY  AS #f2
	 if(infile==NULL) printf("Could not open pdata.hst\n");
	 assert(infile);
	 fseek(infile,2L,SEEK_SET);
	 fread( Planets, PLANTYPE_BYTES, 500, infile);
	 fseek(infile,0L,SEEK_END); fclose( infile );// #f2
	 Loaded = 1;
	}

	memcpy( ball, &Planets[ p - 1], PLANTYPE_BYTES);
	assert(ball->ID == planetslot);

	colonists[p-1] = ball->eleC;
	factories[p-1] = ball->factories;
	defenses[p-1] = ball->SDI;
	mines[p-1] = ball->mines;
	money[p-1] = ball->money;
} //EnD sUb

int LShip (SHIPTYPE *load_me, int shipslot) { //LShip
long x1 ;//AS LONG
long size ;//AS LONG
long S ;//AS LONG
FILE *infile=NULL;
char mini[255];
static SHIPTYPE Ships[ 500];
static Loaded;

	assert(load_me);
	assert(shipslot>=1 && shipslot<=500);
	assert(has_expired(EXP_MONTH,EXP_DAY,EXP_YEAR,1)==0);
	size = SHIPTYPE_BYTES;//107
	S = MAX(1,MIN(500,shipslot));//shipSlot;
	if (!Loaded) {
	  infile = FREEFILE;
	  sprintf(mini,"%sSHIP.HST\0", path);
	  infile = fopen( mini,"rb"); // FOR BINARY  AS #f2
	  if(infile==NULL) printf("Could not open ship.hst\n");
	  assert(infile);
	  fseek( infile, 2L, SEEK_SET);
	  fread( Ships, SHIPTYPE_BYTES, 500, infile);
	  Loaded = 1;
	  fseek(infile,0L,SEEK_END);
	  fclose( infile );// #f2
	  Loaded = 1;
	}

	memcpy( load_me, &Ships[ shipslot - 1], SHIPTYPE_BYTES);

	mapr[shipslot-1] = load_me->pNum;
	if(load_me->ID!=shipslot) {
	//printf("error??? in ship ID %d slot %d race %d name %s (destroyed?)\n",
	//      load_me->ID, shipslot, load_me->pNum, load_me->nm);
	//printf("artificially fixing by setting ID=slot (host.exe bug)\n");
	//printf("this will not affect host data files only program logic.\n");
	load_me->ID = shipslot;
	//sleep(1);
	}
	assert(load_me->ID == shipslot);
	/* check ship integrity here and assume defaults */
	//LHull( load_me->hull );

	return(shipslot);
} //EnD sUb

void LTorp (TORPSPEC *torpv, int n) { //LTorp (n%)
	long size, x1;
	FILE *f1=NULL;

	static TORPSPEC Torps[ 10];
	static Loaded;
	//TORPSPEC torpv;

	assert(torpv); assert(n>=1 && n<=10);
	assert(has_expired(EXP_MONTH,EXP_DAY,EXP_YEAR,1)==0);
	if( n < 1 || n > 10 ) { return; } //EXIT int name_ () {
	size = TORPSPEC_BYTES;//38;
	if (!Loaded) {
	 f1 = FREEFILE;
	 f1 = fopen(  "TORPSPEC.DAT", "rb"); // FOR BINARY  AS #f1
	 if(f1==NULL) printf("Could not open torpspec.dat (known bug see docs)\n");
	 assert(f1);
	 fread( Torps, TORPSPEC_BYTES, 10, f1);
	 fseek(f1,0L,SEEK_END); fclose( f1 );// #f1
	 Loaded = 1;
	}

	memcpy( torpv, &Torps[ n - 1], TORPSPEC_BYTES);
} //EnD sUb


int RefreshABrain()   // im sick of loose code heres general -Miikka
{
  int p;

  if(CLIP_INFO(1)) printf("Refreshing brain\n");

  for(p=1;p<=500;p++){
	 if(rPlanet[p-1]==race) {
		if(rBase[p-1]) abrain[p-1] = ABRAIN_STARBASE;
		if(abrain[p-1]>=ABRAIN_NONE) abrain[p-1] = ABRAIN_MY_PLANET;
	 } else {
		switch(abrain[p-1])
		{
	case ABRAIN_ENEMY:
		break;
	default:
		break;
		}
	 }
#ifdef COMPUTER_CHEATS
	 if(CLIP_CHEAT(2)) {
	 if(rPlanet[p-1] && rPlanet[p-1]!=race) {
		abrain[p-1] = ABRAIN_ENEMY;
	 }
	 }
#endif
  }
  return(0);
}



char *PLANETNAME(int n) {
	char nm[20];// AS STRING * 20
	static char buf[80];
	FILE *f5=NULL;
	long x1;
	int cp;

	assert(n>=1&&n<=500);
	f5 = FREEFILE;
	f5 = fopen(  "PLANET.NM","rb"); // FOR BINARY  AS #f5
	if(f5==NULL) printf("could not open planet.nm (known bug see docs)\n");
	assert(f5);

		x1 = (n - 1) * 20 + 1  ;
		fseek( f5, x1-1, SEEK_SET);
		fread( nm, 20, 1, f5);
	fclose( f5 );// #f5
	//now to clean up name
	for(cp=1;cp<20;cp++) { //note skip first letter
	  if((nm[cp]==' ' && nm[cp-1]==' ')
	 || nm[cp-1]==0 || cp==19) {
		 nm[cp]=0;
	  } else {
		 //if(nm[cp-1]!=' ') hull->nm[cp]=tolower(hull->nm[cp]);
	  }
	}
	sprintf(buf,"%s\0",nm);
	return buf;
}

void PutError(char buf_g[]) {
//long pt ;//AS LONG
//char character;//AS STRING * 1
	printf( buf_g ); printf("\n");
#ifdef SHORT_CIRCUIT
	f4 = FREEFILE
	f4 = fopen(  "CPERROR.LOG" // FOR BINARY  AS #f4
	assert(f4);
		pt = LOF(f4) + 1
		buf_g = buf_g + ek + CHR$(10)
      l = strlen(buf_g)
      for( I = 1 ; I<=l;I++){// l
	 char = buf_g[ I ];
	 fseek( f1, x1-1, SEEK_SET);
	 fwrite(  f4, pt, char
	 pt = pt + 1
      } //NEXT I
   fseek(f4,0L,SEEK_END); fclose( f4 );// #f4

   f4 = fopen(  "CPOLD.LOG" // FOR BINARY  AS #f4
	assert(f4);
      pt = LOF(f4) + 1
      l = strlen(buf_g)
      for( I = 1 ; I<=l;I++){// l
	 char = buf_g[ I ];
	 fseek( f4, x1-1, SEEK_SET);
	 fwrite(  f4, pt, char
	 pt = pt + 1
      } //NEXT I
   fseek(f4,0L,SEEK_END); fclose( f4 );// #f4
#endif UNFINISHED
} //EnD sUb


//#ifdef NEVER_USED
//use this to send messages to other races, communicate etc.
//this way computer players can ask for alliances, etc and
//communicate in general.  they also can send taunting threats
//to humans etc.
void PutMessage (int rc, char gbuf_g[]) { //PutMessage (rc%, gbuf_g)
long pt ;//AS LONG
long ptold ;//AS LONG
long x1 ;//AS LONG
long x2 ;//AS LONG
long x3 ;//AS LONG
long x1old ;//AS LONG
long x2old ;//AS LONG
long x3old ;//AS LONG
//char character; //AS STRING * 1
char m[1024];
int count;
int l;      //length of msg
int lold;  //old length
int I; //string position
FILE *f2=NULL;
//'
//'   this sub stores a message and data on the message for later use
//'MESSPNT.TMP
//'|2 integer (count) |2 integer (race) |4 long (pointer to MESS.TMP) |2 integer (length) |...

//'MESS.TMP
//'| message data | message data |


   sprintf(m,"%s\0",gbuf_g);
   assert( rc <= 11 && rc >= 1 );

   if(m[0]==0) return;//if( m$ = "" ) { EXIT int name_ () {
   f2 = FREEFILE;
   f2 = fopen(  "MESSPNT.TMP","rb+"); // FOR BINARY  AS #f2
   assert(f2);

      fseek( f2, 1-1, SEEK_SET);
      fread( &count, sizeof(count), 1, f2);
      count = count + 1;
      fseek( f2, 1-1, SEEK_SET);
      fwrite( &count, sizeof(count), 1, f2);
      x1 = (count - 1) * 8 + 3;
      x2 = x1 + 2;
      x3 = x2 + 4;
      l = strlen(m);
      if( count > 1 ) {
	 x1old = (count - 2) * 8 + 3;
	 x2old = x1old + 2;
	 x3old = x2old + 4;
	 fseek( f2, x2old-1, SEEK_SET);
	 fread( &ptold, sizeof(ptold), 1, f2);
	 fseek( f2, x3old-1, SEEK_SET);
	 fread( &lold, sizeof(lold), 1, f2);
	 pt = ptold + (lold);
      } else {
	 pt = 1;
      } //If

      fseek( f2, x1-1, SEEK_SET);
      fwrite( &rc, sizeof(rc), 1, f2);
      fseek( f2, x2-1, SEEK_SET);
      fwrite( &pt, sizeof(pt), 1, f2);
      fseek( f2, x3-1, SEEK_SET);
      fwrite( &l, sizeof(l), 1, f2);

   fseek(f2,0L,SEEK_END); fclose( f2 );// #f2
   f2 = fopen(  "MESS.TMP","rb+"); // FOR BINARY  AS #f2
   assert(f2);
      for( I = 1 ; I<=l;I++){// l
	 if( m[I-1] + 13 > 254 ) {
	    m[I-1] = ' ';
	 } //If
	 m[I-1] = m[I-1] + 13;  // some strange encryption? Miikka
	//' fwrite(  f2, pt&, char
	//' pt = pt + 1
      } //NEXT I
      fseek( f2, pt-1, SEEK_SET);
      fwrite( m, strlen(m), 1, f2);//not so sure here WARNING
      pt = pt + 1;
   fseek(f2,0L,SEEK_END); fclose( f2 );// #f2
} //EnD sUb
//#endif

char *RACENAME(int n, int fg) {  // fg is which form of race name
int S;
char buf[80];
static char buf2[40];
FILE *f4 = NULL;
long x1;
char mini[255];


	if( n < 1 || n > 11 ) { return("ErrorRcName"); } //EXIT FUNCTION
	switch( fg ) {
		case 1:
	 S = 30;
	 x1 = (n - 1) * 30 + 1;
	 break;
		case 2:
	 S = 20;
	 x1 = (n - 1) * 20 + 331;;
	 break;
		case 3:
	 S = 12;
	 x1 = (n - 1) * 12 + 551;
	 break;
		default:
	 return("ErrorFgName");
	}

	f4 = FREEFILE;
	sprintf(mini,"%sRACE.NM\0", path);
	f4 = fopen(  mini, "rb"); // FOR BINARY  AS #f4
	if(f4==NULL) printf("cannot open race.nm\n");
	assert(f4);
		fseek( f4, x1-1, SEEK_SET);
		fread( buf, S, 1, f4);  // read in S chars once
	fseek(f4,0L,SEEK_END); fclose( f4 );// #f4

	//for( I = 1 ; I<=strlen(n$);I++){// strlen(n$)
	  // if( ASC(MID$(n$, I, 1)) > 127 || ASC(MID$(n$, I, 1)) < 12 ) {
		 //        MID$(n$, I, 1) = " "
		//} //If
	//} //NEXT I

	//RACENAME = RTRIM$(LTRIM$(n$))
	if(fg==1) buf[29]=0;
	if(fg==2) buf[19]=0;
	if(fg==3) buf[11]=0;
	sprintf(buf2,"%s\0",buf);
	return buf2;
}// FUNCTION




void SaveBrain() {
char F[80];          //SHORT_CIRCUIT
long x1;int I;
FILE *f1=NULL;

	switch(random(4)) {
	  case 0:
	  case 1:
	  case 2:
	  case 3:
	  default:
	printf("Saving AI machine state\n");
	break;
	}

	f1 = FREEFILE;
	sprintf(F,"%sbrain%d.hst\0",path,race);//F$ = "brain" + LTRIM$(RTRIM$(itoa(race))) + ".hst"
	f1 = fopen(  F, "wb"); // FOR BINARY  AS #f1
	if (!f1)
	{
	  printf( "Error: %s\n", strerror( errno));
	  exit( -1);
	}
		for( I = 1 ; I<=500;I++){// 500
	 x1 = I * 2 - 1;
	 fseek( f1, x1-1, SEEK_SET);
	 fwrite( &pbrain[I-1], sizeof(pbrain[I-1]), 1, f1);
		} //NEXT I
		for( I = 1 ; I<=500;I++){// 500
	 x1 = I * 2 - 1 + 1000;
	 fseek( f1, x1-1, SEEK_SET);
	 fwrite( &abrain[I-1], sizeof(abrain[I-1]), 1, f1);
		} //NEXT I
		for( I = 1 ; I<=11;I++){// 11
	 x1 = I * 2 - 1 + 2000;
	 fseek( f1, x1-1, SEEK_SET);
	 fwrite( &ebrain[I-1], sizeof(ebrain[I-1]), 1, f1);
		} //NEXT I
	fseek(f1,0L,SEEK_END); fclose( f1 );// #f1
} //EnD sUb

void SaveHostData() {
int I;
FILE *f1=NULL;
char mini[255];


	printf( "Saving host data.\n");
	f1 = FREEFILE;
	sprintf(mini,"%sSHIPXY.HST\0", path);
	f1 = fopen( mini, "wb"); // FOR BINARY  AS #f1
#ifdef ERROR_TRAP
	if(f1==NULL) { printf("error opening SHIPXY.HST\n"); return; }
#endif
		for( I = 1 ; I<=500;I++){// 500
	 fwrite( &mapx[I-1], sizeof(mapx[I-1]), 1, f1);
	 fwrite( &mapy[I-1], sizeof(mapy[I-1]), 1, f1);
	 fwrite( &mapr[I-1], sizeof(mapr[I-1]), 1, f1);
	 fwrite( &mapm[I-1], sizeof(mapm[I-1]), 1, f1);
		} //NEXT I
	fseek(f1,0L,SEEK_END); fclose( f1 );// #f1

	sprintf(mini,"%sMINES.HST\0", path);
	f1 = fopen(  mini,"wb"); // FOR BINARY  AS #f1
#ifdef ERROR_TRAP
	if(f1==NULL) { printf("error opening MINES.HST\n"); return; }
#endif
	printf( "\n");
		for( I = 1 ; I<=500;I++){// 500
	 fwrite( &xmine[I-1], sizeof(xmine[I-1]), 1, f1);
	 fwrite( &ymine[I-1], sizeof(ymine[I-1]), 1, f1);
	 fwrite( &rmine[I-1], sizeof(rmine[I-1]), 1, f1);
	 fwrite( &zmine[I-1], sizeof(zmine[I-1]), 1, f1);
	 fwrite( &wmine[I-1], sizeof(wmine[I-1]), 1, f1);
		} //NEXT I
	fseek(f1,0L,SEEK_END); fclose( f1 );// #f1

//#ifdef NOT_NEEDED_ANYMORE
	sprintf(mini,"%sXYPLAN.HST\0", path);
	f1 = fopen(  mini, "wb"); // FOR BINARY  AS #f1
#ifdef ERROR_TRAP
	if(f1==NULL) { printf("error opening XYPLAN.HST\n"); return; }
#endif
	printf( "\n");
		for( I = 1 ; I<=500;I++){// 500
	 fwrite( &xPlanet[I-1], sizeof(xPlanet[I-1]), 1, f1);
	 fwrite( &yPlanet[I-1], sizeof(yPlanet[I-1]), 1, f1);
	 fwrite( &rPlanet[I-1], sizeof(rPlanet[I-1]), 1, f1);
		} //NEXT I
	fseek(f1,0L,SEEK_END); fclose( f1 );// #f1

#ifdef DEBUG
	if(CLIP_INFO(4)) printf("exiting SaveHostData\n");
#endif
//#endif NOT_NEEDED_ANYMORE
} //EnD sUb

void SBase(BASETYPE *baseT, int baseslot) {
long x1 ;//AS LONG
long size ;//AS LONG
long b ;//AS LONG
int I;
FILE *outbase=NULL;
char mini[255];


   assert(baseT);
   assert(baseslot<=500 && baseslot>=1);
   assert(rPlanet[baseslot-1]==race||rPlanet[baseslot-1]==0);
   //assert(rBase[baseslot-1]==race); //maybe other races ok

   //do some fixups on bases here
   baseT->storeF = MAX( 0 , baseT->storeF ); //no neg fgtrs
   baseT->damage = MAX( 0 , baseT->damage ); //no neg dam
   baseT->defense = MAX( 0 , MIN( 200, baseT->defense) ); //no neg dam
   for(I=1;I<=10;I++) {
     baseT->storeW[I-1] = MAX( 0,baseT->storeW[I-1]);
     baseT->storeT[I-1] = MAX( 0,baseT->storeT[I-1]);
     baseT->storeTorps[I-1] = MAX( 0,baseT->storeTorps[I-1]);
   }
   for(I=1;I<=20;I++) {
     baseT->storeH[I-1] = MAX( 0,baseT->storeH[I-1]);
   }
   for(I=1;I<=9;I++) {
     baseT->storeE[I-1] = MAX( 0,baseT->storeE[I-1]);
   }
   //end fixups

   size = BASETYPE_BYTES;
   b = baseslot;//baseSlot
   x1 = (b - 1) * size + 3;
   outbase = FREEFILE;
   sprintf(mini,"%sBDATA.HST\0", path);
   outbase = fopen( mini,"rb+"); // FOR BINARY  AS #f2
   if(outbase==NULL) {
     printf("Error opening BDATA.HST in rb+ mode\n");
     assert(outbase);
   }
   fseek( outbase, x1-1, SEEK_SET);
   fwrite( baseT, BASETYPE_BYTES, 1, outbase);
   fseek(outbase,0L,SEEK_END); fclose( outbase );// #f2
} //EnD sUb

void ShipMass() {  //translated
//long x1 ;//AS LONG
//long size ;//AS LONG
//long S ;//AS LONG
int I ;//AS LONG
int w,maxspeed=9;
//FILE *f2=NULL,*f3=NULL,*f4=NULL;
SHIPTYPE me;
HULLSPEC hull;
BEAMSPEC beam;
TORPSPEC torpv;

   //'figures the ships mass and stores mass in mapm[)
   //'mass is in Kilotons
   printf( "Figuring mass of all ships.\n");
	       for( I = 1 ; I<=500;I++){// 500
		  if( mapr[I-1] > 0 ) {
		     w = 0;
		     //shipSlot = I;
		     //assert(me.ID==I);
		     LShip(&me, I);
		     LHull(&hull, me.hull);
		     if( me.eleN < 1 ) { me.mission = 0; }
		     if( me.mission == 10 && me.eleN > 0 ) {
			mapc[me.ID-1] = 1;
		     } else {
			mapc[me.ID-1] = 0;
		     } //If
		     if( me.mission == 9 && me.eleN > 0 && me.pNum == 3 ) {
			switch( me.hull ) {
			   case 21: case 22: case 25: case 26:
			   case 27: case 28: case 29: case 47: case 31:
			      mapc[me.ID-1] = 1;
			      break;
			   case 32: case 33: case 45: case 38: case 36:
			   case 43: case 46: case 44:
			      mapc[me.ID-1] = 1;
			      break;
			   default:
			      break;
			}//SELECT
		     } //If
		     if( me.mission < 7 && (me.tow > 0 || me.iTarget > 0) ) {
			me.tow = 0;
			me.iTarget = 0;
		     } //If
		     if( hull.bays == 0 && me.bays > 0 ) {
			me.torp = 0;
			me.bays = 0;
		     } //If
		     if( hull.torp == 0 && me.tbanks > 0 ) {
			me.tbanks = 0;
			me.torp = 0;
		     } //If
		     if( me.bays < 1 && me.tbanks < 1 && me.torp > 0 ) {
			me.torp = 0;
		     } //If
		     if( (me.damage > 99 && me.pNum != 2) ) {
			me.pNum = 0;       //delete dead ships
			me.ID = 0;
			mapr[I-1] = 0;
		     } //If
		     if( me.damage > 151 && me.pNum == 2 ) {
			me.pNum = 0;        //delete dead lizard ships
			me.ID = 0;
			mapr[I-1] = 0;
		     } //If
		     if( ABS(me.xWay) > 200 || ABS(me.yWay) > 200 ) {
			me.xWay = 0;
			me.yWay = 0;
		     } //If
#ifdef COMPUTER_CHEATS
//this is already handled by host you dont need to do this
		     if(CLIP_CHEAT(2)) {   //repairs 1% per turn in space
		     if( me.damage > 0 && me.eleS >= 5 ) {
			while ( me.damage > 0 && me.eleS >= 5){
			   me.damage = me.damage - 1;
			   me.eleS = me.eleS - 5;
			}
		     } //If
		     }
#endif
		     if( me.damage > 10 ) {
			maxspeed = 10 - me.damage / 10;
			if( me.pNum == 2 ) { maxspeed = maxspeed + 4;}
			if( me.warp > maxspeed ) { me.warp = maxspeed;}
		     } //If
		     if( me.weapon > 0 ) {
			LBeam(&beam,  me.weapon );
			w = w + beam.mass * me.wbanks;
		     } //If
		     if( me.tube > 0 ) {
			if (me.tube > 10) me.tube = 10;
			LTorp(&torpv,  me.tube );
			w = w + torpv.mass * me.tbanks;
		     } //If
		     w = hull.mass + me.torp + me.eleM + me.eleN + me.eleT;
		     w = w + me.eleD + me.col + me.eleS;
		     mapm[I-1] = w;
		     assert(me.ID==I);
		     SShip(&me, I);
		  } //If
	       } //NEXT I
} //EnD sUb

void ShipXYR() { //ShipXYR
int I ;//AS LONG
SHIPTYPE me;


   //'this file makes new XYR data for map*() arrays
   printf( "Getting Ship (X,Y)'s\n");
      for( I = 1 ; I<=500;I++){// 500
	 if( mapr[I-1] > 0 ) {
	    //assert(me.ID==I);
//		 printf( "Reading ship %d\r", I );
		 LShip(&me, I);
	    mapx[I-1] = me.xShip;
	    mapy[I-1] = me.yShip;
	    mapr[I-1] = me.pNum;
	 } //If
      } //NEXT I
} //EnD sUb


int compute_class_hull( int hull )
{
  int result;
  HULLSPEC hullv;
  SHIPTYPE dummyship;

  if(hull > 105 || hull < 1 ) return(0); // no class

  LHull( &hullv, hull );
  LShip( &dummyship, 1 );
  dummyship.hull = hull;

  //if(race==RACE_LIZ) hullv.mass *= 1.5;
  if(has_cloaking_device(&dummyship)) hullv.mass *= 1.3;
  if(has_gravitronic_accelerator(&dummyship)) hullv.mass *= 1.3;
  if(has_glory_device(&dummyship)) hullv.mass *= 1.5;
  if(hullv.weapon + hullv.torp >= 10) hullv.mass *= 1.2;

  //special devices alter ship effective hull mass that is

  if(hull == 105) {
    result = MERLIN;

  } else if(hull == 104 || (hull==97&&fig.Alchemy)) {
    result = REFINERY;

  } else if(hull == 14 || hull==82) {
    result = FUEL_CARRIER;

  } else if(hull==66 || hull==76 || hull==81 || hull==22) {
    result = SPECIAL; //type 9 just like mission 9 is special HACK

  } else {  //now must calculate what it is.... big suck

    if(hullv.mass>150 && ((hullv.bays>2) || (hullv.torp>1) || (hullv.weapon>5))) { //warship
      result = DESTROYER;
      if(hullv.mass > 450 || hullv.tech==10) {
	result = BATTLESHIP;
      }
    } else if(hullv.bays || hullv.torp || hullv.weapon) { //scout
      result = EXPLORER;
      if(hullv.cargo < 15) result = DESTROYER;  //no good as scout

    } else { //egg
      result = EGG;
      if(hullv.cargo>=2600) result = BIG_EGG;
    }


  }
  switch(hull) { //now some special cases
    case 23:  //trex
    case 35:  //victorious
    case 49:  //madon
    case 50:  //bloodfang
    case 63:  //diamondflame
    case 67:  //crystal thunder
      result = BATTLESHIP;
      break;
    case 75: //ss frigate
    case 13: //missouri bship maybe make missouris not dnots?
    case 39: //d19 nefarious
    case 56: //borg chunnel ship
      result = DESTROYER;
      break;
    case 86: //tranquility cruiser
    case 12: //diplomacy cruiser
      result = EXPLORER;
      break;
    default:
      break;
  }

  return(result);
}

int compute_class_ship( SHIPTYPE *me )
{
  int result;
  assert(me);
  assert(me->hull>=1 && me->hull<=105);

  result = compute_class_hull( me->hull );

  return(result);
}


void SortClassList () {     //also do cloaklist  RACE BY RACE ONLY
   int r,x,v,I;
   SHIPTYPE dummyship; //HACK ALERT HACK ALERT

   LShip( &dummyship, 1 );

   for( r = 1 ; r<=11; r++){// 11
      for( I = 1 ; I<=20; I++){// 20
	 v = shipclass[r-1][I-1];
	 x = truehull[r-1][I-1];
	 if(x!=0) v = compute_class_hull( x );
#ifdef DEBUG
	 //if(INFO_CLIP(5)) printf("truehull[%d][%d]==%d ",r-1,I-1,x);
	 if(INFO_CLIP(5)) printf("shipclass[%d][%d]==%d\n",r-1,I-1,v);
#endif
	 classlist[x-1] = v;
#ifdef __HUGE__
	 fuzzyclasslist[x-1][0] = shipfuzzyclass[r-1][I-1][0];
	 fuzzyclasslist[x-1][1] = shipfuzzyclass[r-1][I-1][1];
	 fuzzyclasslist[x-1][2] = shipfuzzyclass[r-1][I-1][2];
#endif __HUGE__
	 //if(INFO_CLIP(5)) printf("classlist[%d]==%d\n",x-1,classlist[x-1]);

	 //Miikka added this for cloak ship data self made addition
	 //v = shipcloak[r-1][I-1];
	 dummyship.hull = truehull[r-1][I-1];
	 v = has_cloaking_device( &dummyship );
	 x = truehull[r-1][I-1];

	 cloaklist[x-1] = v;

      } //NEXT I
   } //NEXT r

   //HACK ALERT HACK ALERT
   //now do last race forcing race dependent ship classification, so
   //klingons may consider the same hull a different class relative
   //to their ship designs etc
   r=race;
   for(I=1;I<=20;I++) {
	 v = shipclass[r-1][I-1];
	 x = truehull[r-1][I-1];
	 if(x!=0) v = compute_class_hull( x );
	 classlist[x-1] = v;
#ifdef __HUGE__
	 fuzzyclasslist[x-1][0] = shipfuzzyclass[r-1][I-1][0];
	 fuzzyclasslist[x-1][1] = shipfuzzyclass[r-1][I-1][1];
	 fuzzyclasslist[x-1][2] = shipfuzzyclass[r-1][I-1][2];
#endif __HUGE__
	 //v = shipcloak[r-1][I-1];
	 dummyship.hull = truehull[r-1][I-1];
	 v = has_cloaking_device( &dummyship );
	 x = truehull[r-1][I-1];
	 cloaklist[x-1] = v;
   }  //now race specifics done, need to call this every time race changes


   for( x = 1 ; x<=105; x++){// 105
      if( classlist[x-1] == 0 ) {
	 printf( "WARNING! : Ship Type %d is undefined! (strange truehull?)\n",x);
      } //If
   } //NEXT x
} //EnD sUb




int can_i_make_it(SHIPTYPE *me) // assumes fuel problems
{
  float eta_exact=0.0;
  float distance_togo_sqr=0.0;
  float distance_per_turn=0.0;  // how far squared i go per turn
  float per_turn_sqr=0.0;
  float time_togo_mutant=0.0;

  long needed_fuel=0;
  ENGSPEC engv;

  assert(me);
  if(me->warp==0) return(0);//cant make it if i dont move you fool

  LEng(&engv, me->eng);

  distance_togo_sqr = me->xWay * me->xWay + me->yWay * me->yWay;
  distance_per_turn = me->warp * me->warp;
  per_turn_sqr = distance_per_turn * distance_per_turn;
  time_togo_mutant = distance_togo_sqr / per_turn_sqr; //still works since 1^2=1

  eta_exact = SQR(time_togo_mutant);
  if(eta_exact>25.0) return(0); // dont bother waiting this long
  //the game might be totally different and you will be intercepted
  //in the meanwhile

  needed_fuel = eta_exact * engv.eng[me->warp-1] * mapm[me->ID-1] / 100000.0;

  //printf("needed fuel %ld for (%d , %d)\n",needed_fuel,me->xWay,me->yWay);

  if(me->eleN>needed_fuel) return(1);
  //consider 0 fuel arrival as not making it to prevent warship jip
  return(0);
}

int waypoint_eta(SHIPTYPE *me) //assumes no fuel problems, use that later
{
  float eta_exact=0.0;
  float distance_togo_sqr=0.0;
  float distance_per_turn=0.0;  // how far squared i go per turn
  float per_turn_sqr=0.0;
  float time_togo_mutant=0.0;
  int eta_integerized=0;

  //long needed_fuel;  //maybe do something fancy here
  //ENGSPEC engv;      // also do check on fuel?

  assert(me);
  if(me->xWay==0 && me->yWay==0) {
	if(INFO_CLIP(5)) {
		printf("Ship %d warp %d eta 0 turns <xway %d, yway %d>\n",
		me->ID, me->warp, me->xWay, me->yWay);
	}
	return(0); //0 turns already there!
  }
  if(me->warp==0) return(9999); //approx never

  distance_togo_sqr = me->xWay * me->xWay + me->yWay * me->yWay;
  distance_per_turn = me->warp * me->warp;
  per_turn_sqr = distance_per_turn * distance_per_turn;
  time_togo_mutant = distance_togo_sqr / per_turn_sqr;
  eta_exact = SQR(time_togo_mutant);

  if(has_gravitronic_accelerator(me)) eta_exact = eta_exact / 2.0;

  eta_integerized = eta_exact;

  if(INFO_CLIP(5)) {
    printf("Ship %d warp %d eta %d turns <xway %d, yway %d>\n",
    me->ID, me->warp, (int)eta_integerized+1, me->xWay, me->yWay);
  }
  return(eta_integerized+1);//+1 ok since probability of exact integer low
}


int has_glory_device(SHIPTYPE *me)
{
  int result=0;

  assert(me);
  assert(me->hull>=1 && me->hull<=105);
  if(fig.glory==0) return(0);

  if(me->hull==39 || me->hull==41) result++;  //d19, saber
  if(me->eleN==0) result=0;

  return(result);
}


int is_science_ship(SHIPTYPE *me)
{
  int result=0;

  assert(me);
  assert(me->hull>=1 && me->hull<=105);
  if(fig.sciencemissions==0) return(0);

  if(me->hull==3 || me->hull==8 || me->hull==64) result++;  //boh,eros,onyx
  if(me->eleN==0) result=0;

  return(result);
}

int has_anti_cloak(SHIPTYPE *me)
{
  int result=0;

  assert(me);
  assert(me->hull>=1 && me->hull<=105);
  if(fig.loki==0) return(0);

  if(me->hull==7) result++;  //loki
  if(me->eleN==0) result=0;

  return(result);
}

int is_pleasure_ship(SHIPTYPE *me)
{
  int result=0;

  assert(me);
  assert(me->hull>=1 && me->hull<=105);
  if(fig.lady==0) return(0);

  if(me->hull==42) result++;  //lady royale
  if(me->eleN==0) result=0;

  return(result);
}


int has_cloaking_device(SHIPTYPE *me)
{
  int result=0;
  //D7 Coldpain
  //D3 Thorn     etc etc
  assert(me);
  if(me->hull==0) return(0); //short circuit for no hull
  assert(me->hull>=1 && me->hull<=105);

  //result=cloaklist[me->hull-1];

  //this is better than relying on cloaklist
  //which does not work for nonstandard truehull specs
  switch(me->hull) {
    case 21: case 22: case 25: case 26: case 27: case 28: case 29:
    case 31: case 32: case 33: case 36: case 38: case 43: case 45:
    case 46: case 47: case 44:
      result++;
      break;
    default:
      break;
  }
  return(result);
}

int can_cloak(SHIPTYPE *me)
{
  int result=0;

  assert(me);
  assert(me->hull>=1 && me->hull<=105);

  if(has_cloaking_device(me)) result=1;

  if(me->damage>=fig.nocloakdamage) return(0);
  if(me->eleN <= fig.cloakburn * (mapm[me->ID-1]/100+1)) return(0);

  return(result);
}


int is_armed(SHIPTYPE *me)
{
  assert(me);
  if(me->eleN==0) return(0);
  if(me->tbanks && me->torp) return(1);
  if(me->bays && me->torp) return(1);
  if(me->wbanks) return(1);

  return(0);
}

int has_gravitronic_accelerator(SHIPTYPE *me) //goes double speed
{
  assert(me);
  //br4, br5, blockaderunner      3,9,12 in armada
  if(me->hull==44) return(1);   //br4
  if(me->hull==45) return(1);   //br5
  if(me->hull==46) return(1);  //blockaderunner
  return(0);
}

int has_hyperwarp(SHIPTYPE *me)   //can jump 350 ly per turn for 50 fuel
{
  if(fig.hyper==0) return(0);
  //pl200 (borg), pl22 (empire), milennium falcon (rebel)
  if(me->hull==87) return(1);   //falcon
  if(me->hull==51) return(1);   //pl200
  if(me->hull==77) return(1);  //pl22
  return(0);
}


int CargoR(SHIPTYPE *me) {
   HULLSPEC hull;
   //SHIPTYPE me;
   int c;

   assert(me);
   LHull(&hull, me->hull);

	c = hull.cargo;
   c = c - me->col - me->eleT - me->eleD - me->eleM - me->eleS;
   c = c - me->torp;
   if( c < 0 ) { c = 0; }
   return(c);//CargoR = c
}// FUNCTION



int FuelR(SHIPTYPE *me) {
   HULLSPEC hull;

   assert(me);
	LHull(&hull, me->hull);
   return(hull.eleN - me->eleN);
}








int check_ship_integrity(SHIPTYPE *check_me)
{
   assert(check_me);
   assert(has_expired(EXP_MONTH,EXP_DAY,EXP_YEAR,1)==0);

   check_me->ID=MAX(1,MIN(500,check_me->ID));
   check_me->pNum=MAX(0,MIN(11,check_me->pNum));
   //for(i=0;i<3;i++) check_me->fCode[i]=MAX(32,MIN(127,check_me->fCode[i]));
   check_me->warp=MAX(0,MIN(9,check_me->warp));
   check_me->xWay=MAX(-200,MIN(200,check_me->xWay));
   check_me->yWay=MAX(-200,MIN(200,check_me->yWay));
   check_me->xShip=MAX(0, MIN(4000, check_me->xShip));
   check_me->yShip=MAX(0,MIN(4000,check_me->yShip));
   check_me->eng=MAX(1,MIN(10,check_me->eng));
   check_me->hull=MAX(1,MIN(105,check_me->hull));
   check_me->weapon=MAX(0,MIN(10,check_me->weapon));
   check_me->wbanks=MAX(0,MIN(10,check_me->wbanks));
   check_me->bays=MAX(0,MIN(10,check_me->bays));
   check_me->tube=MAX(0,MIN(10,check_me->tube));
   check_me->torp=MAX(0,MIN(9999,check_me->torp));
   check_me->tbanks=MAX(0,MIN(10,check_me->tbanks));
   check_me->enemy=MAX(0,MIN(11,check_me->enemy));
   check_me->tow=MAX(0,MIN(500,check_me->tow));
   //check_me->damage=MAX(0,MIN(200,check_me->damage));  // can be dead
   check_me->crew=MAX(0,MIN(9999,check_me->crew));
   check_me->col=MAX(0,MIN(9999,check_me->col));
   check_me->eleN=MAX(0,MIN(9999,check_me->eleN));
   check_me->eleT=MAX(0,MIN(9999,check_me->eleT));
   check_me->eleD=MAX(0,MIN(9999,check_me->eleD));
   check_me->eleM=MAX(0,MIN(9999,check_me->eleM));
   check_me->eleS=MAX(0,MIN(9999,check_me->eleS));
   check_me->cash=MAX(0,MIN(10000,check_me->cash));

   return(check_me->ID);
}



void SPlanet (PLANTYPE *ball, int planetslot) { //SPlanet
long size ;//AS LONG
long x1 ;//AS LONG
long p ;//AS LONG
FILE *outfile=NULL;
char mini[255];

   assert(planetslot);
   assert(planetslot<=500);
   assert(ball);
   assert(rPlanet[planetslot-1]==race || rPlanet[planetslot-1]==0);
   assert(ball->ID==planetslot);


   size = PLANTYPE_BYTES;//85
   p = planetslot;//planetSlot;
   x1 = (p - 1) * size + 3;
   outfile = FREEFILE;
   sprintf(mini,"%sPDATA.HST\0", path);
   outfile = fopen( mini , "rb+"); // FOR BINARY  AS #f2
   if(outfile==NULL) printf("Could not open pdata.hst\n");
   assert(outfile);
#ifdef ERROR_TRAP
   assert(ball->eleD>=0);
   assert(ball->eleN>=0);
   assert(ball->eleT>=0);
   assert(ball->eleM>=0);
   assert(ball->eleC>=0);
   assert(ball->money>=0);
   assert(ball->pNum==race||ball->pNum==0);
#endif
   fseek( outfile, x1-1, SEEK_SET);
   fwrite( ball, PLANTYPE_BYTES, 1, outfile);
   fseek(outfile,0L,SEEK_END); fclose( outfile );// #f2
   //rPlanet[planetslot-1] = ball->pNum;

   //here we store data in arrays for fast reference later so dont
   //have to keep reloading the planet over and over and over again
   //update arrays here
   colonists[p-1] = ball->eleC;
   factories[p-1] = ball->factories;
   defenses[p-1] = ball->SDI;
   mines[p-1] = ball->mines;
   money[p-1] = ball->money;
}

void SShip(SHIPTYPE *save_me, int shipslot) { //SShip
long x1 ;//AS LONG
long size ;//AS LONG
long S ;//AS LONG
FILE *outfile=NULL;
char mini[255];


   assert(save_me);
   assert(shipslot<=500 && shipslot>=1);
   assert(mapr[shipslot-1]==race);
   assert(save_me->pNum==race);
   assert(save_me->ID==shipslot);
   //check_ship_integrity(save_me);
   assert(save_me->ID==shipslot);

   size = SHIPTYPE_BYTES;//107 sizeof(me) should be this
   S = shipslot;//shipSlot;
   x1 = (S - 1) * size + 3;//dont know why Miikka
   outfile = FREEFILE;
   sprintf(mini,"%sSHIP.HST\0", path);
   outfile = fopen( mini, "rb+" ); // FOR BINARY  AS #f2
   if(outfile==NULL) printf("Could not open ship.hst\n");
   assert(outfile);
      fseek( outfile, x1-1, SEEK_SET);
      if(fwrite( save_me, SHIPTYPE_BYTES, 1, outfile )==0) {
	 printf("ERROR: write failed to SHIP.HST\n");
      };
   fseek(outfile,0L,SEEK_END); fclose( outfile );// #f2
   if( mapr[S-1] != save_me->pNum ) {
      //BEEP
      //sprintf( buf_g ,"WARNING: A ship may have vanished.  player #" + itoa(mapr[S)) + " or " + itoa(me.pNum)
      //printf( buf_g );
      ///PutError buf_g
      printf("WARNING: A ship may have vanished.  player #%d or %d\n", mapr[S-1], save_me->pNum);
   } //If
   mapr[S-1] = save_me->pNum;
} //EnD sUb


#ifdef NEVER_USED
void StoreNewMess (int rc, char m[]) { //StoreNewMess (rc%, m$)
#ifdef UNFINISHED
'
'   this sub stores a message and data on the message for later use
'   in the event that a player misses a turn
'MESSPNT.NEW
'|2 integer (count) |2 integer (race) |4 long (pointer to MESS.TMP) |2 integer (length) |...

'MESS.NEW
'| message data | message data |

DIM pt ;//AS LONG
DIM ptold ;//AS LONG
DIM char AS STRING * 1
DIM x1 ;//AS LONG
DIM x2 ;//AS LONG
DIM x3 ;//AS LONG
DIM x1old ;//AS LONG
DIM x2old ;//AS LONG
DIM x3old ;//AS LONG

   if( m$ = "" ) { EXIT int name_ () {
   f3 = FREEFILE
   f1 = fopen(  "MESSPNT.NEW" // FOR BINARY  AS #f3
      fread(  f3, 1, count
      count = count + 1
      fwrite(  f3, 1, count
      x1 = (count - 1) * 8 + 3
      x2 = x1 + 2
      x3 = x2 + 4
      l = strlen(m$)
      if( count > 1 ) {
	 x1old = (count - 2) * 8 + 3
	 x2old = x1old + 2
	 x3old = x2old + 4
	 fread(  f3, x2old, ptold
	 fread(  f3, x3old, lold
	 pt = ptold + (lold)
      } else {
	 pt = 1
      } //If
      fwrite(  f3, x1, rc
      fwrite(  f3, x2, pt
      fwrite(  f3, x3, l
   fseek(f3,0L,SEEK_END); fclose( f3 );// #f3
   f3 = fopen(  "MESS.NEW" // FOR BINARY  AS #f3
      for( I = 1 ; I<=l;I++){// l
	 char = MID$(m$, I, 1)
	 fwrite(  f3, pt, char
	 pt = pt + 1
      } //NEXT I
   fseek(f3,0L,SEEK_END); fclose( f3 );// #f3
#endif
   rc++; m++;
} //EnD sUb
#endif NEVER_USED







char *RNDNAME(SHIPTYPE *me) {    //should load in names file for each race
		     //ship class dependent names too maybe?
   int r;

   assert(me);
   assert(race>=1 && race <=11);
   assert(classlist[me->hull-1]>=1 && classlist[me->hull-1]<=9);

   r = random(75)+1;

   r=MAX(MIN(r,75),1);

   return((char *)shipname[r-1]);

//   return (char *) "USS Error      \0";
}
